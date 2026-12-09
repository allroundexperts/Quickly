"""LinkedIn channel API: accounts, live login and lead lists."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.linkedin import tokens
from app.linkedin.leads_import import parse_leads_csv
from app.linkedin.models import (
    ACCOUNT_ACTIVE,
    ACCOUNT_PAUSED,
    ACCOUNT_PENDING_LOGIN,
    PROXY_PROTOCOLS,
    LinkedInAccount,
    LinkedInLead,
    LinkedInLeadList,
    LinkedInLeadListMember,
)
from app.linkedin.worker_client import WorkerUnavailable, call_worker

log = logging.getLogger("quickly.linkedin")

router = APIRouter(prefix="/api/linkedin", tags=["linkedin"])

MAX_CSV_BYTES = 10 * 1024 * 1024
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class ProxyFields(BaseModel):
    proxy_protocol: str = Field(default="http")
    proxy_host: str = Field(..., min_length=1, max_length=255)
    proxy_port: int = Field(..., ge=1, le=65535)
    proxy_username: str | None = Field(default=None, max_length=255)
    # Empty on update keeps the stored password.
    proxy_password: str | None = Field(default=None, max_length=1024)

    @field_validator("proxy_protocol")
    @classmethod
    def _protocol(cls, v: str) -> str:
        v = v.lower()
        if v not in PROXY_PROTOCOLS:
            raise ValueError("proxy_protocol must be http, https or socks5")
        return v

    @field_validator("proxy_host")
    @classmethod
    def _host(cls, v: str) -> str:
        v = v.strip()
        if "://" in v or "/" in v or " " in v:
            raise ValueError("Enter only the proxy host name or IP, without http:// or a path")
        return v


class AccountCreate(ProxyFields):
    name: str = Field(..., min_length=1, max_length=255)


class AccountUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    proxy_protocol: str | None = None
    proxy_host: str | None = Field(default=None, min_length=1, max_length=255)
    proxy_port: int | None = Field(default=None, ge=1, le=65535)
    proxy_username: str | None = Field(default=None, max_length=255)
    proxy_password: str | None = Field(default=None, max_length=1024)
    timezone: str | None = None
    work_start: str | None = None
    work_end: str | None = None
    work_days: list[int] | None = None
    daily_invite_cap: int | None = Field(default=None, ge=0, le=100)
    weekly_invite_cap: int | None = Field(default=None, ge=0, le=200)
    daily_message_cap: int | None = Field(default=None, ge=0, le=150)
    warmup_enabled: bool | None = None

    @field_validator("proxy_protocol")
    @classmethod
    def _protocol(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.lower()
        if v not in PROXY_PROTOCOLS:
            raise ValueError("proxy_protocol must be http, https or socks5")
        return v

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str | None) -> str | None:
        if v is None:
            return v
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown timezone. Use a name like Asia/Karachi or Europe/London.")
        return v

    @field_validator("work_start", "work_end")
    @classmethod
    def _hhmm(cls, v: str | None) -> str | None:
        if v is not None and not _HHMM.match(v):
            raise ValueError("Use HH:MM for working hours")
        return v

    @field_validator("work_days")
    @classmethod
    def _days(cls, v: list[int] | None) -> list[int] | None:
        if v is None:
            return v
        days = sorted(set(v))
        if not days or any(d < 0 or d > 6 for d in days):
            raise ValueError("work_days must be 0 (Mon) to 6 (Sun), at least one")
        return days


class AccountOut(BaseModel):
    id: int
    name: str
    status: str
    status_reason: str | None
    profile_name: str | None
    profile_url: str | None
    proxy_protocol: str
    proxy_host: str
    proxy_port: int
    proxy_username: str | None
    has_proxy_password: bool
    proxy_ip: str | None
    proxy_country: str | None
    proxy_checked_at: datetime | None
    has_session: bool
    session_saved_at: datetime | None
    timezone: str
    work_start: str
    work_end: str
    work_days: list[int]
    daily_invite_cap: int
    weekly_invite_cap: int
    daily_message_cap: int
    warmup_enabled: bool
    warmup_started_at: datetime | None
    created_at: datetime | None

    @classmethod
    def of(cls, a: LinkedInAccount) -> "AccountOut":
        return cls(
            id=a.id,
            name=a.name,
            status=a.status,
            status_reason=a.status_reason,
            profile_name=a.profile_name,
            profile_url=a.profile_url,
            proxy_protocol=a.proxy_protocol,
            proxy_host=a.proxy_host,
            proxy_port=a.proxy_port,
            proxy_username=a.proxy_username,
            has_proxy_password=bool(a.proxy_password),
            proxy_ip=a.proxy_ip,
            proxy_country=a.proxy_country,
            proxy_checked_at=a.proxy_checked_at,
            has_session=bool(a.session_cookies),
            session_saved_at=a.session_saved_at,
            timezone=a.timezone,
            work_start=a.work_start,
            work_end=a.work_end,
            work_days=list(a.work_days or []),
            daily_invite_cap=a.daily_invite_cap,
            weekly_invite_cap=a.weekly_invite_cap,
            daily_message_cap=a.daily_message_cap,
            warmup_enabled=a.warmup_enabled,
            warmup_started_at=a.warmup_started_at,
            created_at=a.created_at,
        )


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


async def _get_account(db: AsyncSession, account_id: int) -> LinkedInAccount:
    account = await db.get(LinkedInAccount, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="LinkedIn account not found")
    return account


async def _run_proxy_check(db: AsyncSession, account: LinkedInAccount) -> None:
    """Ask the worker to test the proxy; it writes the result to the account row."""
    await db.commit()  # the worker reads the row from its own session
    try:
        await call_worker("/internal/proxy-check", {"account_id": account.id})
    except WorkerUnavailable as exc:
        account.status_reason = f"Proxy not tested: {exc}"
        await db.commit()
        return
    await db.refresh(account)


@router.get("/accounts", response_model=list[AccountOut])
async def list_accounts(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(LinkedInAccount).order_by(LinkedInAccount.id))).scalars().all()
    return [AccountOut.of(a) for a in rows]


@router.post("/accounts", response_model=AccountOut, status_code=201)
async def create_account(body: AccountCreate, db: AsyncSession = Depends(get_db)):
    account = LinkedInAccount(
        name=body.name.strip(),
        proxy_protocol=body.proxy_protocol,
        proxy_host=body.proxy_host,
        proxy_port=body.proxy_port,
        proxy_username=(body.proxy_username or "").strip() or None,
        proxy_password=body.proxy_password or None,
    )
    db.add(account)
    await db.flush()
    await _run_proxy_check(db, account)
    return AccountOut.of(account)


@router.get("/accounts/{account_id}", response_model=AccountOut)
async def get_account(account_id: int, db: AsyncSession = Depends(get_db)):
    return AccountOut.of(await _get_account(db, account_id))


@router.patch("/accounts/{account_id}", response_model=AccountOut)
async def update_account(account_id: int, body: AccountUpdate, db: AsyncSession = Depends(get_db)):
    account = await _get_account(db, account_id)
    data = body.model_dump(exclude_unset=True)

    start = data.get("work_start", account.work_start)
    end = data.get("work_end", account.work_end)
    if _minutes(end) - _minutes(start) < 60:
        raise HTTPException(status_code=422, detail="Working hours must span at least one hour")

    proxy_changed = False
    for key in ("proxy_protocol", "proxy_host", "proxy_port", "proxy_username"):
        if key in data and data[key] != getattr(account, key):
            value = data[key]
            if key == "proxy_username":
                value = (value or "").strip() or None
            if key == "proxy_host":
                value = value.strip()
            setattr(account, key, value)
            proxy_changed = True
    if data.get("proxy_password"):
        account.proxy_password = data["proxy_password"]
        proxy_changed = True

    for key in (
        "name", "timezone", "work_start", "work_end", "work_days",
        "daily_invite_cap", "weekly_invite_cap", "daily_message_cap", "warmup_enabled",
    ):
        if key in data and data[key] is not None:
            setattr(account, key, data[key].strip() if key == "name" else data[key])

    if proxy_changed:
        await _run_proxy_check(db, account)
    return AccountOut.of(account)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


@router.post("/accounts/{account_id}/proxy-check", response_model=AccountOut)
async def recheck_proxy(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await _get_account(db, account_id)
    await _run_proxy_check(db, account)
    return AccountOut.of(account)


@router.post("/accounts/{account_id}/pause", response_model=AccountOut)
async def pause_account(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await _get_account(db, account_id)
    if account.status == ACCOUNT_ACTIVE:
        account.status = ACCOUNT_PAUSED
    return AccountOut.of(account)


@router.post("/accounts/{account_id}/resume", response_model=AccountOut)
async def resume_account(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await _get_account(db, account_id)
    if account.status == ACCOUNT_PAUSED:
        account.status = ACCOUNT_ACTIVE if account.session_cookies else ACCOUNT_PENDING_LOGIN
    return AccountOut.of(account)


@router.delete("/accounts/{account_id}", status_code=204)
async def delete_account(account_id: int, db: AsyncSession = Depends(get_db)):
    account = await _get_account(db, account_id)
    await db.delete(account)
    await db.commit()
    try:
        await call_worker("/internal/delete-profile", {"account_id": account_id}, timeout=15)
    except WorkerUnavailable:
        log.warning("Could not delete browser profile for LinkedIn account %s", account_id)


@router.post("/accounts/{account_id}/live-login")
async def start_live_login(account_id: int, db: AsyncSession = Depends(get_db)):
    """Mint a 15-minute token for the live-login WebSocket served by the worker."""
    account = await _get_account(db, account_id)
    if not account.proxy_ip:
        raise HTTPException(status_code=409, detail="Test the proxy successfully before signing in")
    token = tokens.live_login_token(account.id)
    return {"ws_path": f"/api/linkedin/live-login?token={token}", "expires_in": 900}


# ---------------------------------------------------------------------------
# Lead lists
# ---------------------------------------------------------------------------


class LeadListOut(BaseModel):
    id: int
    name: str
    file_name: str | None
    lead_count: int
    created_at: datetime | None


class LeadOut(BaseModel):
    id: int
    profile_url: str
    first_name: str | None
    last_name: str | None
    company: str | None
    title: str | None
    custom_data: dict


@router.get("/lists", response_model=list[LeadListOut])
async def list_lead_lists(db: AsyncSession = Depends(get_db)):
    count = (
        select(LinkedInLeadListMember.list_id, func.count().label("n"))
        .group_by(LinkedInLeadListMember.list_id)
        .subquery()
    )
    rows = (
        await db.execute(
            select(LinkedInLeadList, func.coalesce(count.c.n, 0))
            .outerjoin(count, count.c.list_id == LinkedInLeadList.id)
            .order_by(LinkedInLeadList.created_at.desc(), LinkedInLeadList.id.desc())
        )
    ).all()
    return [
        LeadListOut(id=l.id, name=l.name, file_name=l.file_name, lead_count=n, created_at=l.created_at)
        for l, n in rows
    ]


@router.post("/lists", status_code=201)
async def upload_lead_list(
    file: UploadFile = File(...),
    name: str = Form(default=""),
    db: AsyncSession = Depends(get_db),
):
    raw = await file.read(MAX_CSV_BYTES + 1)
    if not raw:
        raise HTTPException(status_code=422, detail="The file is empty")
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 10 MB. Split it into smaller lists.")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")

    parsed = parse_leads_csv(text)
    if not parsed.url_column:
        raise HTTPException(
            status_code=422,
            detail='No column with LinkedIn profile URLs was found. Add a column named "LinkedIn URL".',
        )
    if not parsed.leads:
        raise HTTPException(status_code=422, detail="No valid LinkedIn profile URLs were found in the file")

    file_name = (file.filename or "").strip() or None
    list_name = name.strip() or re.sub(r"\.csv$", "", file_name or "", flags=re.I) or "Untitled list"
    lead_list = LinkedInLeadList(name=list_name[:255], file_name=file_name)
    db.add(lead_list)
    await db.flush()

    urls = [l.profile_url for l in parsed.leads]
    existing: dict[str, int] = {}
    for i in range(0, len(urls), 1000):
        chunk = urls[i : i + 1000]
        for lead_id, url in (
            await db.execute(select(LinkedInLead.id, LinkedInLead.profile_url).where(LinkedInLead.profile_url.in_(chunk)))
        ).all():
            existing[url] = lead_id

    # New leads are created; leads already known keep their details.
    new_leads = [
        LinkedInLead(
            profile_url=l.profile_url,
            first_name=l.first_name,
            last_name=l.last_name,
            company=l.company,
            title=l.title,
            custom_data=l.custom_data,
        )
        for l in parsed.leads
        if l.profile_url not in existing
    ]
    db.add_all(new_leads)
    await db.flush()
    ids = list(existing.values()) + [l.id for l in new_leads]
    db.add_all([LinkedInLeadListMember(list_id=lead_list.id, lead_id=lead_id) for lead_id in ids])
    await db.flush()

    return {
        "list_id": lead_list.id,
        "imported": len(parsed.leads),
        "new": len(new_leads),
        "existing": len(existing),
        "invalid_rows": parsed.invalid_rows,
        "duplicate_rows": parsed.duplicate_rows,
        "columns": parsed.mapped,
    }


@router.get("/lists/{list_id}")
async def get_lead_list(list_id: int, page: int = 1, page_size: int = 100, db: AsyncSession = Depends(get_db)):
    lead_list = await db.get(LinkedInLeadList, list_id)
    if lead_list is None:
        raise HTTPException(status_code=404, detail="List not found")
    page = max(1, page)
    page_size = min(max(1, page_size), 500)
    total = (
        await db.execute(select(func.count()).select_from(LinkedInLeadListMember).where(LinkedInLeadListMember.list_id == list_id))
    ).scalar_one()
    leads = (
        await db.execute(
            select(LinkedInLead)
            .join(LinkedInLeadListMember, LinkedInLeadListMember.lead_id == LinkedInLead.id)
            .where(LinkedInLeadListMember.list_id == list_id)
            .order_by(LinkedInLeadListMember.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    return {
        "id": lead_list.id,
        "name": lead_list.name,
        "file_name": lead_list.file_name,
        "created_at": lead_list.created_at,
        "total": total,
        "page": page,
        "page_size": page_size,
        "leads": [
            LeadOut(
                id=l.id,
                profile_url=l.profile_url,
                first_name=l.first_name,
                last_name=l.last_name,
                company=l.company,
                title=l.title,
                custom_data=l.custom_data or {},
            )
            for l in leads
        ],
    }


@router.delete("/lists/{list_id}", status_code=204)
async def delete_lead_list(list_id: int, db: AsyncSession = Depends(get_db)):
    """Deletes the list only; its leads stay because campaigns may use them."""
    lead_list = await db.get(LinkedInLeadList, list_id)
    if lead_list is None:
        raise HTTPException(status_code=404, detail="List not found")
    await db.delete(lead_list)
