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


# ---------------------------------------------------------------------------
# Campaigns
# ---------------------------------------------------------------------------

from app.linkedin import campaign_logic, planning  # noqa: E402
from app.linkedin.models import (  # noqa: E402
    LinkedInAction,
    LinkedInCampaign,
    LinkedInCampaignAccount,
    LinkedInCampaignLead,
    LinkedInStep,
)
from app.time import utcnow  # noqa: E402

LEAD_STATES = ("queued", "invited", "connected", "messaging", "replied", "finished", "failed", "skipped")


class StepIn(BaseModel):
    step_type: str
    wait_days: int = Field(default=0, ge=0, le=90)
    body: str | None = Field(default=None, max_length=planning.MESSAGE_MAX_CHARS)


class CampaignIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


class CampaignUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    steps: list[StepIn] | None = None
    account_ids: list[int] | None = None

    @field_validator("steps")
    @classmethod
    def _steps(cls, steps: list[StepIn] | None) -> list[StepIn] | None:
        if steps is None:
            return steps
        if not steps or steps[0].step_type != "connect":
            raise ValueError("The first step must be a connection request")
        if len(steps) > 10:
            raise ValueError("A campaign can have at most 10 steps")
        for i, s in enumerate(steps):
            if s.step_type not in ("connect", "message"):
                raise ValueError("step_type must be connect or message")
            if i > 0 and s.step_type != "message":
                raise ValueError("Only the first step can be a connection request")
            if s.step_type == "connect" and s.body and len(s.body) > planning.NOTE_MAX_CHARS:
                raise ValueError(f"A connection note can be at most {planning.NOTE_MAX_CHARS} characters")
            if s.step_type == "message" and not (s.body or "").strip():
                raise ValueError(f"Message {i} is empty")
        return steps


async def _get_campaign(db: AsyncSession, campaign_id: int) -> LinkedInCampaign:
    campaign = await db.get(LinkedInCampaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return campaign


async def _state_counts(db: AsyncSession, campaign_ids: list[int] | None = None) -> dict[int, dict[str, int]]:
    q = select(LinkedInCampaignLead.campaign_id, LinkedInCampaignLead.state, func.count()).group_by(
        LinkedInCampaignLead.campaign_id, LinkedInCampaignLead.state
    )
    if campaign_ids is not None:
        q = q.where(LinkedInCampaignLead.campaign_id.in_(campaign_ids))
    out: dict[int, dict[str, int]] = {}
    for cid, state, n in (await db.execute(q)).all():
        out.setdefault(cid, {s: 0 for s in LEAD_STATES})[state] = n
    return out


async def _invite_counts(db: AsyncSession, campaign_ids: list[int] | None = None) -> dict[int, tuple[int, int]]:
    """Requests this campaign actually sent, and how many of those were accepted.

    Leads who were already 1st-degree connections never got a request, so they are left
    out of the acceptance rate.
    """
    q = (
        select(
            LinkedInCampaignLead.campaign_id,
            func.count(LinkedInCampaignLead.invited_at),
            func.count(LinkedInCampaignLead.connected_at),
        )
        .where(LinkedInCampaignLead.invited_at.is_not(None))
        .group_by(LinkedInCampaignLead.campaign_id)
    )
    if campaign_ids is not None:
        q = q.where(LinkedInCampaignLead.campaign_id.in_(campaign_ids))
    return {cid: (sent, accepted) for cid, sent, accepted in (await db.execute(q)).all()}


def _funnel(counts: dict[str, int], invites: tuple[int, int] = (0, 0)) -> dict:
    total = sum(counts.values())
    connected = sum(counts.get(s, 0) for s in ("connected", "messaging", "replied", "finished"))
    return {
        "total": total,
        "invited": invites[0],
        "accepted": invites[1],
        "connected": connected,
        "replied": counts.get("replied", 0),
        "by_state": counts,
    }


async def _campaign_out(db: AsyncSession, c: LinkedInCampaign) -> dict:
    steps = await campaign_logic.steps_for(db, c.id)
    account_ids = (
        await db.execute(select(LinkedInCampaignAccount.account_id).where(LinkedInCampaignAccount.campaign_id == c.id))
    ).scalars().all()
    counts = (await _state_counts(db, [c.id])).get(c.id, {s: 0 for s in LEAD_STATES})
    invites = (await _invite_counts(db, [c.id])).get(c.id, (0, 0))
    return {
        "id": c.id,
        "name": c.name,
        "status": c.status,
        "created_at": c.created_at,
        "steps": [{"step_type": s.step_type, "wait_days": s.wait_days, "body": s.body} for s in steps],
        "account_ids": sorted(account_ids),
        "stats": _funnel(counts, invites),
    }


@router.get("/campaigns")
async def list_campaigns(db: AsyncSession = Depends(get_db)):
    campaigns = (await db.execute(select(LinkedInCampaign).order_by(LinkedInCampaign.id.desc()))).scalars().all()
    counts = await _state_counts(db)
    invites = await _invite_counts(db)
    return [
        {
            "id": c.id,
            "name": c.name,
            "status": c.status,
            "created_at": c.created_at,
            "stats": _funnel(counts.get(c.id, {s: 0 for s in LEAD_STATES}), invites.get(c.id, (0, 0))),
        }
        for c in campaigns
    ]


@router.post("/campaigns", status_code=201)
async def create_campaign(body: CampaignIn, db: AsyncSession = Depends(get_db)):
    campaign = LinkedInCampaign(name=body.name.strip())
    db.add(campaign)
    await db.flush()
    # Start every campaign with a connection request and one follow-up to edit.
    db.add_all(
        [
            LinkedInStep(campaign_id=campaign.id, position=0, step_type="connect", wait_days=0, body=""),
            LinkedInStep(
                campaign_id=campaign.id,
                position=1,
                step_type="message",
                wait_days=1,
                body="Hi {{first_name}}, thanks for connecting!",
            ),
        ]
    )
    await db.flush()
    return await _campaign_out(db, campaign)


@router.get("/campaigns/{campaign_id}")
async def get_campaign(campaign_id: int, db: AsyncSession = Depends(get_db)):
    return await _campaign_out(db, await _get_campaign(db, campaign_id))


@router.put("/campaigns/{campaign_id}")
async def update_campaign(campaign_id: int, body: CampaignUpdate, db: AsyncSession = Depends(get_db)):
    campaign = await _get_campaign(db, campaign_id)
    if body.name is not None:
        campaign.name = body.name.strip()
    if body.steps is not None:
        existing = await campaign_logic.steps_for(db, campaign.id)
        for s in existing:
            await db.delete(s)
        await db.flush()
        db.add_all(
            [
                LinkedInStep(
                    campaign_id=campaign.id,
                    position=i,
                    step_type=s.step_type,
                    wait_days=0 if i == 0 else s.wait_days,
                    body=(s.body or "").strip(),
                )
                for i, s in enumerate(body.steps)
            ]
        )
    if body.account_ids is not None:
        ids = sorted(set(body.account_ids))
        found = (await db.execute(select(LinkedInAccount.id).where(LinkedInAccount.id.in_(ids)))).scalars().all()
        if len(found) != len(ids):
            raise HTTPException(status_code=422, detail="Unknown LinkedIn account")
        current = (
            await db.execute(select(LinkedInCampaignAccount).where(LinkedInCampaignAccount.campaign_id == campaign.id))
        ).scalars().all()
        for row in current:
            if row.account_id not in ids:
                await db.delete(row)
        have = {row.account_id for row in current}
        db.add_all([LinkedInCampaignAccount(campaign_id=campaign.id, account_id=i) for i in ids if i not in have])
    await db.flush()
    return await _campaign_out(db, campaign)


class EnrollIn(BaseModel):
    list_id: int


@router.post("/campaigns/{campaign_id}/leads")
async def add_list_to_campaign(campaign_id: int, body: EnrollIn, db: AsyncSession = Depends(get_db)):
    campaign = await _get_campaign(db, campaign_id)
    if await db.get(LinkedInLeadList, body.list_id) is None:
        raise HTTPException(status_code=404, detail="List not found")
    return await campaign_logic.enroll_list(db, campaign, body.list_id)


@router.get("/campaigns/{campaign_id}/leads")
async def list_campaign_leads(
    campaign_id: int, state: str | None = None, page: int = 1, page_size: int = 100, db: AsyncSession = Depends(get_db)
):
    await _get_campaign(db, campaign_id)
    page, page_size = max(1, page), min(max(1, page_size), 500)
    q = select(LinkedInCampaignLead).where(LinkedInCampaignLead.campaign_id == campaign_id)
    if state:
        q = q.where(LinkedInCampaignLead.state == state)
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    from sqlalchemy.orm import selectinload

    rows = (
        await db.execute(
            q.options(selectinload(LinkedInCampaignLead.lead), selectinload(LinkedInCampaignLead.account))
            .order_by(LinkedInCampaignLead.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "leads": [
            {
                "id": cl.id,
                "state": cl.state,
                "current_step": cl.current_step,
                "next_action_at": cl.next_action_at,
                "invited_at": cl.invited_at,
                "connected_at": cl.connected_at,
                "replied_at": cl.replied_at,
                "error": cl.error,
                "account": cl.account.name if cl.account else None,
                "lead": {
                    "id": cl.lead.id,
                    "profile_url": cl.lead.profile_url,
                    "name": " ".join(x for x in (cl.lead.first_name, cl.lead.last_name) if x) or None,
                    "company": cl.lead.company,
                },
            }
            for cl in rows
        ],
    }


@router.post("/campaigns/{campaign_id}/start")
async def start_campaign(campaign_id: int, db: AsyncSession = Depends(get_db)):
    campaign = await _get_campaign(db, campaign_id)
    out = await _campaign_out(db, campaign)
    problems = []
    if not out["account_ids"]:
        problems.append("choose at least one LinkedIn account")
    if out["stats"]["total"] == 0:
        problems.append("add a lead list")
    if not out["steps"] or out["steps"][0]["step_type"] != "connect":
        problems.append("start the sequence with a connection request")
    if problems:
        raise HTTPException(status_code=422, detail="Before starting, " + " and ".join(problems) + ".")
    campaign.status = "active"
    await db.flush()
    return await _campaign_out(db, campaign)


@router.post("/campaigns/{campaign_id}/pause")
async def pause_campaign(campaign_id: int, db: AsyncSession = Depends(get_db)):
    campaign = await _get_campaign(db, campaign_id)
    if campaign.status == "active":
        campaign.status = "paused"
    await db.flush()
    return await _campaign_out(db, campaign)


@router.delete("/campaigns/{campaign_id}", status_code=204)
async def delete_campaign(campaign_id: int, db: AsyncSession = Depends(get_db)):
    campaign = await _get_campaign(db, campaign_id)
    await db.delete(campaign)


@router.post("/preview")
async def preview_template(body: dict, db: AsyncSession = Depends(get_db)):
    """Render a template against a sample lead from a campaign (or a placeholder lead)."""
    template = str(body.get("body") or "")
    lead = None
    if body.get("campaign_id"):
        lead = (
            await db.execute(
                select(LinkedInLead)
                .join(LinkedInCampaignLead, LinkedInCampaignLead.lead_id == LinkedInLead.id)
                .where(LinkedInCampaignLead.campaign_id == int(body["campaign_id"]))
                .limit(1)
            )
        ).scalar_one_or_none()
    if lead is None:
        lead = LinkedInLead(first_name="Jane", last_name="Doe", company="Acme", title="CTO", custom_data={})
    text = planning.render(template, lead)
    return {"text": text, "chars": len(text)}


# ---------------------------------------------------------------------------
# Activity and usage
# ---------------------------------------------------------------------------


@router.get("/activity")
async def activity(
    account_id: int | None = None, campaign_id: int | None = None, limit: int = 100, db: AsyncSession = Depends(get_db)
):
    from sqlalchemy.orm import selectinload

    q = select(LinkedInAction).order_by(LinkedInAction.id.desc()).limit(min(max(1, limit), 500))
    if account_id:
        q = q.where(LinkedInAction.account_id == account_id)
    if campaign_id:
        q = q.join(LinkedInCampaignLead, LinkedInCampaignLead.id == LinkedInAction.campaign_lead_id).where(
            LinkedInCampaignLead.campaign_id == campaign_id
        )
    rows = (await db.execute(q.options(selectinload(LinkedInAction.account)))).scalars().all()
    lead_names: dict[int, str] = {}
    cl_ids = [a.campaign_lead_id for a in rows if a.campaign_lead_id]
    if cl_ids:
        for cl_id, first, last, url in (
            await db.execute(
                select(LinkedInCampaignLead.id, LinkedInLead.first_name, LinkedInLead.last_name, LinkedInLead.profile_url)
                .join(LinkedInLead, LinkedInLead.id == LinkedInCampaignLead.lead_id)
                .where(LinkedInCampaignLead.id.in_(cl_ids))
            )
        ).all():
            lead_names[cl_id] = " ".join(x for x in (first, last) if x) or url
    return [
        {
            "id": a.id,
            "account": a.account.name if a.account else None,
            "action_type": a.action_type,
            "status": a.status,
            "lead": lead_names.get(a.campaign_lead_id),
            "error": a.error,
            "at": a.done_at or a.started_at or a.scheduled_at,
            "payload": a.payload,
        }
        for a in rows
    ]


@router.get("/usage")
async def usage(db: AsyncSession = Depends(get_db)):
    """Today's sends and remaining budget per account (in each account's local day)."""
    now = utcnow()
    accounts = (await db.execute(select(LinkedInAccount).order_by(LinkedInAccount.id))).scalars().all()
    out = []
    for a in accounts:
        b = await campaign_logic.budgets(db, a, now)
        out.append(
            {
                "account_id": a.id,
                **b,
                "warmup_cap": planning.warmup_cap(a, now),
                "working_now": planning.is_working_time(a, now),
            }
        )
    return out
