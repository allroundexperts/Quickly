"""LinkedIn outreach: scheduling rules, campaign API and state transitions."""

import random
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.linkedin import campaign_logic as logic
from app.linkedin import planning
from app.linkedin.models import (
    LinkedInAccount,
    LinkedInCampaignLead,
    LinkedInLead,
    LinkedInLeadList,
    LinkedInLeadListMember,
)
from app.routers import linkedin as router


def _acct(**kw):
    base = dict(
        id=7, timezone="Asia/Karachi", work_start="09:00", work_end="18:00", work_days=[0, 1, 2, 3, 4, 5, 6],
        daily_invite_cap=15, weekly_invite_cap=80, daily_message_cap=20, warmup_enabled=True,
        warmup_started_at=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------------------
# planning
# ---------------------------------------------------------------------------


def test_one_rest_day_per_week():
    for account_id in range(1, 30):
        week = [date(2026, 12, 7) + timedelta(days=i) for i in range(7)]  # Mon..Sun
        assert sum(planning.is_rest_day(account_id, d) for d in week) == 1


def test_working_time_respects_timezone_days_and_shifted_start():
    a = _acct(work_days=[0, 1, 2, 3, 4])
    # Find a weekday that isn't this account's rest day.
    day = next(
        date(2026, 12, 7) + timedelta(days=i)
        for i in range(5)
        if not planning.is_rest_day(a.id, date(2026, 12, 7) + timedelta(days=i))
    )
    start, end = planning.day_window(a, day)
    assert 540 <= start <= 600 and end == 1080
    # 17:00 Karachi = 12:00 UTC: inside hours
    assert planning.is_working_time(a, datetime.combine(day, datetime.min.time()) + timedelta(hours=12))
    # 03:00 Karachi = 22:00 UTC the day before: outside
    assert not planning.is_working_time(a, datetime.combine(day, datetime.min.time()) - timedelta(hours=2))
    # Saturday is not a work day
    saturday = date(2026, 12, 12)
    assert not planning.is_working_time(a, datetime.combine(saturday, datetime.min.time()) + timedelta(hours=8))


def test_warmup_ramps_to_cap():
    start = datetime(2026, 12, 1, 8)
    a = _acct(warmup_started_at=start)
    assert planning.warmup_cap(a, start) == 5
    assert planning.warmup_cap(a, start + timedelta(days=3)) == 11
    assert planning.warmup_cap(a, start + timedelta(days=30)) == 15
    assert planning.warmup_cap(_acct(warmup_enabled=False, warmup_started_at=start), start) == 15


def test_daily_jitter_stays_within_20_percent_and_varies():
    values = {planning.jittered(20, 1, date(2026, 12, 1) + timedelta(days=i), "invite") for i in range(30)}
    assert min(values) >= 16 and max(values) <= 20
    assert len(values) > 2
    assert planning.jittered(0, 1, date(2026, 12, 1), "invite") == 0


def test_invite_budget_respects_weekly_cap():
    a = _acct(warmup_enabled=False, daily_invite_cap=20, weekly_invite_cap=80)
    now = datetime(2026, 12, 9, 8)
    assert planning.invite_budget(a, now, sent_today=0, sent_this_week=79) == 1
    assert planning.invite_budget(a, now, sent_today=0, sent_this_week=80) == 0
    assert planning.invite_budget(a, now, sent_today=25, sent_this_week=25) == 0


def test_delays_are_irregular_and_bounded():
    rng = random.Random(1)
    delays = [planning.action_delay_seconds(rng) for _ in range(500)]
    assert min(delays) >= 45 and max(delays) <= 600
    assert any(d > 240 for d in delays)  # occasional long break
    assert len({round(d) for d in delays}) > 100


def test_next_session_spreads_budget():
    a = _acct(work_days=list(range(7)))
    now = datetime(2026, 12, 9, 5)  # 10:00 Karachi
    nxt = planning.next_session_at(a, now, budget_left=12, rng=random.Random(3))
    assert timedelta(minutes=20) <= nxt - now <= timedelta(hours=4)


def test_acceptance_guard():
    assert not planning.acceptance_too_low([False] * 10)  # too few to judge
    assert planning.acceptance_too_low([True] * 4 + [False] * 21)
    assert not planning.acceptance_too_low([True] * 5 + [False] * 20)


def test_render_template():
    lead = SimpleNamespace(first_name="Jane", last_name=None, company="Acme", title="CTO",
                           custom_data={"Industry": "SaaS", "Pain point": "hiring"})
    assert planning.render("Hi {{first_name}}, {{ company }} in {{industry}}?", lead) == "Hi Jane, Acme in SaaS?"
    assert planning.render("About {{pain_point}} {{unknown}}.", lead) == "About hiring."
    assert planning.render("Hi {{last_name}}!", lead) == "Hi!"
    assert planning.render(None, lead) == ""


# ---------------------------------------------------------------------------
# campaign API and transitions
# ---------------------------------------------------------------------------


async def _account(session, name="A1"):
    a = LinkedInAccount(name=name, proxy_host="p", proxy_port=1, status="active", session_cookies="[]",
                        work_days=[0, 1, 2, 3, 4, 5, 6], warmup_enabled=False)
    session.add(a)
    await session.flush()
    return a


async def _list_with(session, n=3, prefix="p"):
    lst = LinkedInLeadList(name="L")
    session.add(lst)
    await session.flush()
    for i in range(n):
        lead = LinkedInLead(profile_url=f"https://www.linkedin.com/in/{prefix}{i}", first_name=f"N{i}", custom_data={})
        session.add(lead)
        await session.flush()
        session.add(LinkedInLeadListMember(list_id=lst.id, lead_id=lead.id))
    await session.flush()
    return lst


@pytest.mark.asyncio
async def test_campaign_setup_and_start_validation(session):
    c = await router.create_campaign(router.CampaignIn(name="Founders"), db=session)
    assert [s["step_type"] for s in c["steps"]] == ["connect", "message"]

    with pytest.raises(HTTPException) as exc:
        await router.start_campaign(c["id"], db=session)
    assert "account" in exc.value.detail and "lead list" in exc.value.detail

    a = await _account(session)
    lst = await _list_with(session)
    out = await router.update_campaign(
        c["id"],
        router.CampaignUpdate(
            account_ids=[a.id],
            steps=[
                router.StepIn(step_type="connect", body="Hi {{first_name}}"),
                router.StepIn(step_type="message", wait_days=1, body="Thanks {{first_name}}"),
                router.StepIn(step_type="message", wait_days=3, body="Following up"),
            ],
        ),
        db=session,
    )
    assert out["account_ids"] == [a.id] and len(out["steps"]) == 3
    assert await router.add_list_to_campaign(c["id"], router.EnrollIn(list_id=lst.id), db=session) == {
        "added": 3, "already_in_campaign": 0,
    }
    assert (await router.add_list_to_campaign(c["id"], router.EnrollIn(list_id=lst.id), db=session))["added"] == 0
    started = await router.start_campaign(c["id"], db=session)
    assert started["status"] == "active" and started["stats"]["total"] == 3


def test_step_validation():
    with pytest.raises(ValueError):
        router.CampaignUpdate(steps=[router.StepIn(step_type="message", body="x")])
    with pytest.raises(ValueError):
        router.CampaignUpdate(steps=[router.StepIn(step_type="connect", body="x" * 301)])
    with pytest.raises(ValueError):
        router.CampaignUpdate(steps=[router.StepIn(step_type="connect"), router.StepIn(step_type="message", body=" ")])
    with pytest.raises(ValueError):
        router.CampaignUpdate(steps=[router.StepIn(step_type="connect"), router.StepIn(step_type="connect")])


async def _active_campaign(session, accounts, lst):
    c = await router.create_campaign(router.CampaignIn(name="C"), db=session)
    await router.update_campaign(
        c["id"],
        router.CampaignUpdate(
            account_ids=[a.id for a in accounts],
            steps=[
                router.StepIn(step_type="connect", body=""),
                router.StepIn(step_type="message", wait_days=1, body="m1"),
                router.StepIn(step_type="message", wait_days=3, body="m2"),
            ],
        ),
        db=session,
    )
    await router.add_list_to_campaign(c["id"], router.EnrollIn(list_id=lst.id), db=session)
    await router.start_campaign(c["id"], db=session)
    return c["id"]


@pytest.mark.asyncio
async def test_full_lead_lifecycle(session):
    a = await _account(session)
    lst = await _list_with(session, n=2)
    cid = await _active_campaign(session, [a], lst)
    now = datetime(2026, 12, 9, 6)

    picked = await logic.pick_invites(session, a, 5)
    assert len(picked) == 2 and all(cl.account_id == a.id for cl in picked)
    cl = picked[0]
    await logic.mark_invited(session, cl, now)
    logic.log_action(session, a.id, "invite", now, campaign_lead_id=cl.id)
    await session.flush()
    assert (await logic.count_done(session, a.id, "invite", now - timedelta(hours=1))) == 1

    # Accepted two hours later: first message due a day after acceptance.
    await logic.mark_connected(session, cl, now + timedelta(hours=2))
    assert cl.state == "connected" and cl.current_step == 1
    assert cl.next_action_at == now + timedelta(hours=2, days=1)
    assert await logic.due_messages(session, a, now + timedelta(hours=3), 5) == []
    assert await logic.due_messages(session, a, now + timedelta(days=2), 5) == [cl]

    await logic.mark_message_sent(session, cl, now + timedelta(days=2))
    assert (cl.state, cl.current_step) == ("messaging", 2)
    assert cl.next_action_at == now + timedelta(days=5)
    await logic.mark_message_sent(session, cl, now + timedelta(days=5))
    assert cl.state == "finished" and cl.next_action_at is None

    # Pausing the campaign stops all work.
    other = picked[1]
    await logic.mark_invited(session, other, now)
    await logic.mark_connected(session, other, now)
    await router.pause_campaign(cid, db=session)
    assert await logic.due_messages(session, a, now + timedelta(days=9), 5) == []
    assert await logic.pick_invites(session, a, 5) == []


@pytest.mark.asyncio
async def test_two_accounts_never_take_the_same_lead_and_cross_campaign_lock(session):
    a1, a2 = await _account(session, "A1"), await _account(session, "A2")
    lst = await _list_with(session, n=3)
    await _active_campaign(session, [a1, a2], lst)

    first = await logic.pick_invites(session, a1, 2)
    second = await logic.pick_invites(session, a2, 5)
    assert {cl.id for cl in first}.isdisjoint({cl.id for cl in second})
    assert len(first) + len(second) == 3

    # The same people in a second campaign are skipped once contacted in the first.
    for cl in first + second:
        await logic.mark_invited(session, cl, datetime(2026, 12, 9))
    lst2 = await _list_with(session, n=0)
    for cl in first:
        session.add(LinkedInLeadListMember(list_id=lst2.id, lead_id=cl.lead_id))
    await session.flush()
    await _active_campaign(session, [a1], lst2)
    assert await logic.pick_invites(session, a1, 5) == []
    skipped = [cl for cl in (await session.execute(
        __import__("sqlalchemy").select(LinkedInCampaignLead).where(LinkedInCampaignLead.state == "skipped")
    )).scalars().all()]
    assert len(skipped) == len(first)


@pytest.mark.asyncio
async def test_acceptance_outcomes_only_count_week_old_requests(session):
    a = await _account(session)
    lst = await _list_with(session, n=3)
    await _active_campaign(session, [a], lst)
    now = datetime(2026, 12, 20)
    cls = await logic.pick_invites(session, a, 3)
    await logic.mark_invited(session, cls[0], now - timedelta(days=10))
    await logic.mark_connected(session, cls[0], now - timedelta(days=9))
    await logic.mark_invited(session, cls[1], now - timedelta(days=8))
    await logic.mark_invited(session, cls[2], now - timedelta(days=2))  # too recent to judge
    await session.flush()
    assert sorted(await logic.acceptance_outcomes(session, a.id, now)) == [False, True]


@pytest.mark.asyncio
async def test_preview_and_usage(session):
    res = await router.preview_template({"body": "Hi {{first_name}} at {{company}}"}, db=session)
    assert res == {"text": "Hi Jane at Acme", "chars": 15}
    a = await _account(session)
    usage = await router.usage(db=session)
    assert usage[0]["account_id"] == a.id and usage[0]["invites_today"] == 0
