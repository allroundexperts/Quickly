"""LinkedIn channel: CSV parsing, account API, lead list upload and tokens."""

import io

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.linkedin import tokens
from app.linkedin.leads_import import normalize_profile_url, parse_leads_csv
from app.linkedin.models import LinkedInAccount, LinkedInLead
from app.routers import linkedin as router


# ---------------------------------------------------------------------------
# CSV parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.linkedin.com/in/jane-doe/",
        "linkedin.com/in/Jane-Doe",
        "http://uk.linkedin.com/in/jane-doe?trk=abc",
        " https://www.linkedin.com/in/jane-doe/details/experience ",
    ],
)
def test_normalize_profile_url_variants(raw):
    assert normalize_profile_url(raw) == "https://www.linkedin.com/in/jane-doe"


@pytest.mark.parametrize(
    "raw",
    ["https://www.linkedin.com/company/acme", "https://example.com/in/jane", "", None, "not a url"],
)
def test_normalize_profile_url_rejects(raw):
    assert normalize_profile_url(raw) is None


def test_parse_maps_headers_keeps_extra_columns_and_counts_skips():
    csv_text = "\n".join(
        [
            "First Name,Last Name,Company,Job Title,LinkedIn URL,Industry",
            "Jane,Doe,Acme,CTO,https://www.linkedin.com/in/jane-doe/,SaaS",
            "Jane,Doe,Acme,CTO,linkedin.com/in/jane-doe,SaaS",
            "Bob,Ray,Beta,CEO,not a url,Fintech",
            "Ali,Khan,Gamma,VP,https://pk.linkedin.com/in/ali-khan,",
        ]
    )
    r = parse_leads_csv(csv_text)
    assert [l.profile_url for l in r.leads] == [
        "https://www.linkedin.com/in/jane-doe",
        "https://www.linkedin.com/in/ali-khan",
    ]
    assert (r.duplicate_rows, r.invalid_rows) == (1, 1)
    jane = r.leads[0]
    assert (jane.first_name, jane.last_name, jane.company, jane.title) == ("Jane", "Doe", "Acme", "CTO")
    assert jane.custom_data == {"Industry": "SaaS"}
    assert r.leads[1].custom_data == {}


def test_parse_finds_url_column_by_values_and_semicolons():
    r = parse_leads_csv("name;link\nJane;https://www.linkedin.com/in/jane\n")
    assert r.url_column == "link"
    assert r.leads[0].custom_data == {"name": "Jane"}


def test_parse_without_url_column():
    r = parse_leads_csv("name,email\nJane,j@x.com\n")
    assert r.url_column is None
    assert r.invalid_rows == 1


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_worker(monkeypatch, session):
    """Stand in for the worker: a proxy check writes an exit IP to the account."""
    calls = []

    async def _call(path, payload, timeout=90.0):
        calls.append((path, payload))
        if path == "/internal/proxy-check":
            account = await session.get(LinkedInAccount, payload["account_id"])
            account.proxy_ip = "203.0.113.7"
            account.proxy_country = "PK"
            account.timezone = "Asia/Karachi"
            await session.flush()
            return {"ok": True, "ip": "203.0.113.7", "country": "PK"}
        return {"ok": True}

    monkeypatch.setattr(router, "call_worker", _call)
    return calls


async def _create(session, **overrides):
    body = router.AccountCreate(
        name="Sibtain",
        proxy_host="gate.example.com",
        proxy_port=7000,
        proxy_username="user",
        proxy_password="secret",
        **overrides,
    )
    return await router.create_account(body, db=session)


@pytest.mark.asyncio
async def test_create_account_runs_proxy_check_and_hides_secrets(session, fake_worker):
    out = await _create(session)
    assert fake_worker == [("/internal/proxy-check", {"account_id": out.id})]
    assert out.status == "pending_login"
    assert out.proxy_ip == "203.0.113.7"
    assert out.timezone == "Asia/Karachi"
    assert out.has_proxy_password is True
    dumped = out.model_dump()
    assert "proxy_password" not in dumped and "session_cookies" not in dumped
    assert "secret" not in str(dumped)


@pytest.mark.asyncio
async def test_create_account_when_worker_is_down(session, monkeypatch):
    async def _down(*_a, **_k):
        raise router.WorkerUnavailable("no route")

    monkeypatch.setattr(router, "call_worker", _down)
    out = await _create(session)
    assert out.proxy_ip is None
    assert out.status_reason.startswith("Proxy not tested")


def test_proxy_host_must_be_bare():
    with pytest.raises(ValueError):
        router.AccountCreate(name="x", proxy_host="http://gate.example.com", proxy_port=1)
    with pytest.raises(ValueError):
        router.AccountCreate(name="x", proxy_host="gate", proxy_port=1, proxy_protocol="ftp")


@pytest.mark.asyncio
async def test_update_settings_and_proxy(session, fake_worker):
    out = await _create(session)
    fake_worker.clear()

    updated = await router.update_account(
        out.id,
        router.AccountUpdate(daily_invite_cap=12, work_start="10:00", work_end="17:30", warmup_enabled=False),
        db=session,
    )
    assert (updated.daily_invite_cap, updated.work_start, updated.work_end, updated.warmup_enabled) == (
        12, "10:00", "17:30", False,
    )
    assert fake_worker == []  # settings alone don't re-test the proxy

    # An empty password keeps the stored one; a host change re-tests the proxy.
    updated = await router.update_account(
        out.id, router.AccountUpdate(proxy_host="other.example.com", proxy_password=""), db=session
    )
    assert updated.proxy_host == "other.example.com"
    assert updated.has_proxy_password is True
    assert [c[0] for c in fake_worker] == ["/internal/proxy-check"]


@pytest.mark.asyncio
async def test_update_rejects_short_working_day_and_bad_timezone(session, fake_worker):
    out = await _create(session)
    with pytest.raises(HTTPException) as exc:
        await router.update_account(out.id, router.AccountUpdate(work_start="09:00", work_end="09:30"), db=session)
    assert exc.value.status_code == 422
    with pytest.raises(ValueError):
        router.AccountUpdate(timezone="Mars/Olympus")
    with pytest.raises(ValueError):
        router.AccountUpdate(work_days=[7])


@pytest.mark.asyncio
async def test_pause_resume(session, fake_worker):
    out = await _create(session)
    account = await session.get(LinkedInAccount, out.id)
    account.status = "active"
    account.session_cookies = "[]"
    await session.flush()

    assert (await router.pause_account(out.id, db=session)).status == "paused"
    assert (await router.resume_account(out.id, db=session)).status == "active"


@pytest.mark.asyncio
async def test_live_login_token(session, fake_worker):
    out = await _create(session)
    res = await router.start_live_login(out.id, db=session)
    token = res["ws_path"].split("token=")[1]
    assert tokens.verify(token, tokens.LIVE_LOGIN)["sub"] == str(out.id)
    with pytest.raises(ValueError):
        tokens.verify(token, tokens.INTERNAL)
    with pytest.raises(ValueError):
        tokens.verify("garbage", tokens.LIVE_LOGIN)


@pytest.mark.asyncio
async def test_live_login_needs_a_working_proxy(session, monkeypatch):
    async def _down(*_a, **_k):
        raise router.WorkerUnavailable("no route")

    monkeypatch.setattr(router, "call_worker", _down)
    out = await _create(session)
    with pytest.raises(HTTPException) as exc:
        await router.start_live_login(out.id, db=session)
    assert exc.value.status_code == 409


# ---------------------------------------------------------------------------
# Lead lists
# ---------------------------------------------------------------------------


def _upload(text: str, filename: str = "prospects.csv") -> UploadFile:
    return UploadFile(io.BytesIO(text.encode()), filename=filename, headers=Headers({"content-type": "text/csv"}))


@pytest.mark.asyncio
async def test_upload_list_dedupes_against_existing_leads(session):
    session.add(LinkedInLead(profile_url="https://www.linkedin.com/in/ali-khan", first_name="Ali", custom_data={}))
    await session.flush()

    csv_text = (
        "First Name,Last Name,LinkedIn URL\n"
        "Jane,Doe,https://www.linkedin.com/in/jane-doe/\n"
        "Ali,K,linkedin.com/in/ali-khan\n"
        "Bad,Row,nope\n"
    )
    res = await router.upload_lead_list(file=_upload(csv_text), name="", db=session)
    assert (res["imported"], res["new"], res["existing"], res["invalid_rows"]) == (2, 1, 1, 1)

    lists = await router.list_lead_lists(db=session)
    assert [(l.name, l.lead_count) for l in lists] == [("prospects", 2)]

    detail = await router.get_lead_list(res["list_id"], db=session)
    assert detail["total"] == 2
    # Existing lead keeps its original details.
    ali = next(l for l in detail["leads"] if l.profile_url.endswith("ali-khan"))
    assert ali.last_name is None

    await router.delete_lead_list(res["list_id"], db=session)
    await session.flush()
    assert await router.list_lead_lists(db=session) == []
    # Leads survive list deletion.
    assert await session.get(LinkedInLead, ali.id) is not None


@pytest.mark.asyncio
async def test_upload_list_errors(session):
    with pytest.raises(HTTPException) as exc:
        await router.upload_lead_list(file=_upload("name,email\nJane,j@x.com\n"), name="", db=session)
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        await router.upload_lead_list(file=_upload(""), name="", db=session)
    assert exc.value.status_code == 422
