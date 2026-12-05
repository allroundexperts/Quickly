"""Settings → Email Verification: optionally skip "unknown" / "catch_all" leads when sending."""
import pytest
from sqlalchemy import select

from app.campaign_lead_status import (
    campaign_lead_may_receive_sends,
    set_skipped_verification_statuses,
    verification_blocked_statuses,
)
from app.models import CampaignLead, Lead, QueueSlot
from app.routers.schedule import recalculate_all_campaigns


def test_default_blocks_only_bad_statuses():
    assert verification_blocked_statuses() == {"invalid", "risky", "pending"}


@pytest.mark.parametrize("skipped,status,allowed", [
    ((), "unknown", True),
    ((), "catch_all", True),
    (("unknown",), "unknown", False),
    (("unknown",), "catch_all", True),
    (("catch_all",), "catch_all", False),
    (("unknown", "catch_all"), "valid", True),
    (("unknown", "catch_all"), None, True),  # never verified is still sent
    (("valid",), "valid", True),  # only unknown/catch_all can be skipped
])
def test_may_receive_sends_respects_skip(skipped, status, allowed):
    set_skipped_verification_statuses(skipped)
    lead = Lead(email="a@example.com", email_verification_status=status)
    cl = CampaignLead(enrollment_status="active", sending_paused=False)
    assert campaign_lead_may_receive_sends(cl, lead) is allowed


async def _queued_emails(session):
    rows = await session.execute(
        select(Lead.email)
        .join(CampaignLead, CampaignLead.lead_id == Lead.id)
        .join(QueueSlot, QueueSlot.campaign_lead_id == CampaignLead.id)
    )
    return set(rows.scalars())


@pytest.mark.asyncio
async def test_settings_save_persists_and_queue_follows(session, monkeypatch):
    from tests.conftest import (
        make_campaign, make_campaign_inbox, make_campaign_lead, make_inbox, make_lead, make_sequence,
    )
    from app.routers import settings as settings_router

    inbox = await make_inbox(session, email="skip-inbox@test.com")
    campaign = await make_campaign(session, sending_days=[0, 1, 2, 3, 4, 5, 6])
    await make_campaign_inbox(session, campaign.id, inbox.id)
    await make_sequence(session, campaign.id)
    for email, status in [
        ("valid@example.com", "valid"),
        ("unknown@example.com", "unknown"),
        ("catchall@example.com", "catch_all"),
        ("invalid@example.com", "invalid"),
    ]:
        lead = await make_lead(session, email=email)
        lead.email_verification_status = status
        await make_campaign_lead(session, campaign.id, lead.id)
    await session.commit()

    # The save endpoint rebuilds the queue in the background; record that it asked to.
    spawned = []

    async def _fake_recalc():
        spawned.append(True)
    import app.routers.schedule as schedule_mod
    monkeypatch.setattr(schedule_mod, "run_recalculate_all_in_new_session", _fake_recalc)

    await recalculate_all_campaigns(session)
    await session.commit()
    assert await _queued_emails(session) == {
        "valid@example.com", "unknown@example.com", "catchall@example.com",
    }

    payload = settings_router._EmailVerificationSettings(skip_unknown=True)
    await settings_router.save_email_verification_settings(payload, session)
    cfg = await settings_router.get_email_verification_settings(session)
    assert cfg["skip_unknown"] is True and cfg["skip_catch_all"] is False

    await recalculate_all_campaigns(session)
    await session.commit()
    assert await _queued_emails(session) == {"valid@example.com", "catchall@example.com"}

    # Omitted fields (e.g. the Enable toggle's save) keep the stored value
    await settings_router.save_email_verification_settings(
        settings_router._EmailVerificationSettings(), session
    )
    assert (await settings_router.get_email_verification_settings(session))["skip_unknown"] is True

    payload = settings_router._EmailVerificationSettings(skip_unknown=False, skip_catch_all=True)
    await settings_router.save_email_verification_settings(payload, session)
    await recalculate_all_campaigns(session)
    await session.commit()
    assert await _queued_emails(session) == {"valid@example.com", "unknown@example.com"}

    import asyncio
    await asyncio.sleep(0)
    # Two changes → two rebuilds; the no-op save in between does not trigger one
    assert len(spawned) == 2
