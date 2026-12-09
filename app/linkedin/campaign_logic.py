"""Campaign state transitions and work selection for the LinkedIn engine.

States of a campaign lead::

    queued ──invite sent──▶ invited ──accepted──▶ connected ──1st message──▶ messaging
       │                       │                                              │
       │ already connected ────┼──────────────▶ connected                    ├─ last step ─▶ finished
       │                       └─ no reply in 21 days ─▶ (withdraw, M3)      └─ they reply ─▶ replied
       └─ skipped (lead already contacted elsewhere) / failed
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.linkedin import planning
from app.linkedin.models import (
    LinkedInAccount,
    LinkedInAction,
    LinkedInCampaign,
    LinkedInCampaignAccount,
    LinkedInCampaignLead,
    LinkedInLeadListMember,
    LinkedInStep,
)

ACTIVE_LEAD_STATES = ("invited", "connected", "messaging")


async def enroll_list(db: AsyncSession, campaign: LinkedInCampaign, list_id: int) -> dict:
    """Add a lead list's members to a campaign; leads already in it are skipped."""
    member_ids = (
        await db.execute(select(LinkedInLeadListMember.lead_id).where(LinkedInLeadListMember.list_id == list_id))
    ).scalars().all()
    existing = set(
        (
            await db.execute(select(LinkedInCampaignLead.lead_id).where(LinkedInCampaignLead.campaign_id == campaign.id))
        ).scalars().all()
    )
    new = [lead_id for lead_id in dict.fromkeys(member_ids) if lead_id not in existing]
    db.add_all([LinkedInCampaignLead(campaign_id=campaign.id, lead_id=lead_id) for lead_id in new])
    await db.flush()
    return {"added": len(new), "already_in_campaign": len(member_ids) - len(new)}


async def count_done(db: AsyncSession, account_id: int, action_type: str, since: datetime) -> int:
    return (
        await db.execute(
            select(func.count())
            .select_from(LinkedInAction)
            .where(
                LinkedInAction.account_id == account_id,
                LinkedInAction.action_type == action_type,
                LinkedInAction.status == "done",
                LinkedInAction.done_at >= since,
            )
        )
    ).scalar_one()


async def budgets(db: AsyncSession, account: LinkedInAccount, now: datetime) -> dict:
    day_start = planning.local_day_start_utc(account.timezone, now)
    invites_today = await count_done(db, account.id, "invite", day_start)
    invites_week = await count_done(db, account.id, "invite", now - timedelta(days=7))
    messages_today = await count_done(db, account.id, "message", day_start)
    return {
        "invites_today": invites_today,
        "invites_week": invites_week,
        "messages_today": messages_today,
        "invite_budget": planning.invite_budget(account, now, invites_today, invites_week),
        "message_budget": planning.message_budget(account, now, messages_today),
    }


async def _lead_busy_elsewhere(db: AsyncSession, cl: LinkedInCampaignLead) -> bool:
    """True if another campaign is already working this person."""
    other = (
        await db.execute(
            select(LinkedInCampaignLead.id).where(
                LinkedInCampaignLead.lead_id == cl.lead_id,
                LinkedInCampaignLead.id != cl.id,
                LinkedInCampaignLead.state.in_(ACTIVE_LEAD_STATES + ("replied", "finished")),
            ).limit(1)
        )
    ).first()
    return other is not None


async def pick_invites(db: AsyncSession, account: LinkedInAccount, limit: int) -> list[LinkedInCampaignLead]:
    """Queued leads from active campaigns that use this account, oldest first."""
    if limit <= 0:
        return []
    rows = (
        await db.execute(
            select(LinkedInCampaignLead)
            .join(LinkedInCampaign, LinkedInCampaign.id == LinkedInCampaignLead.campaign_id)
            .join(
                LinkedInCampaignAccount,
                and_(
                    LinkedInCampaignAccount.campaign_id == LinkedInCampaign.id,
                    LinkedInCampaignAccount.account_id == account.id,
                ),
            )
            .where(
                LinkedInCampaign.status == "active",
                LinkedInCampaignLead.state == "queued",
                or_(LinkedInCampaignLead.account_id.is_(None), LinkedInCampaignLead.account_id == account.id),
            )
            .options(selectinload(LinkedInCampaignLead.lead))
            .order_by(LinkedInCampaignLead.id)
            .limit(limit * 3)
        )
    ).scalars().all()
    picked: list[LinkedInCampaignLead] = []
    for cl in rows:
        if await _lead_busy_elsewhere(db, cl):
            cl.state = "skipped"
            cl.error = "Already contacted in another LinkedIn campaign"
            continue
        cl.account_id = account.id  # claim it so no other account takes it
        picked.append(cl)
        if len(picked) >= limit:
            break
    await db.flush()
    return picked


async def due_messages(db: AsyncSession, account: LinkedInAccount, now: datetime, limit: int) -> list[LinkedInCampaignLead]:
    if limit <= 0:
        return []
    return list(
        (
            await db.execute(
                select(LinkedInCampaignLead)
                .join(LinkedInCampaign, LinkedInCampaign.id == LinkedInCampaignLead.campaign_id)
                .where(
                    LinkedInCampaign.status == "active",
                    LinkedInCampaignLead.account_id == account.id,
                    LinkedInCampaignLead.state.in_(("connected", "messaging")),
                    LinkedInCampaignLead.next_action_at.is_not(None),
                    LinkedInCampaignLead.next_action_at <= now,
                )
                .options(selectinload(LinkedInCampaignLead.lead))
                .order_by(LinkedInCampaignLead.next_action_at)
                .limit(limit)
            )
        ).scalars().all()
    )


async def invited_leads(db: AsyncSession, account: LinkedInAccount) -> list[LinkedInCampaignLead]:
    return list(
        (
            await db.execute(
                select(LinkedInCampaignLead)
                .where(LinkedInCampaignLead.account_id == account.id, LinkedInCampaignLead.state == "invited")
                .options(selectinload(LinkedInCampaignLead.lead))
            )
        ).scalars().all()
    )


async def steps_for(db: AsyncSession, campaign_id: int) -> list[LinkedInStep]:
    return list(
        (
            await db.execute(select(LinkedInStep).where(LinkedInStep.campaign_id == campaign_id).order_by(LinkedInStep.position))
        ).scalars().all()
    )


def _schedule_step(cl: LinkedInCampaignLead, steps: list[LinkedInStep], index: int, base: datetime) -> None:
    """Point the lead at step *index*, or finish it when there is none."""
    if index >= len(steps):
        cl.state = "finished"
        cl.next_action_at = None
        return
    cl.current_step = index
    cl.next_action_at = base + timedelta(days=steps[index].wait_days or 0)


async def mark_invited(db: AsyncSession, cl: LinkedInCampaignLead, now: datetime) -> None:
    cl.state = "invited"
    cl.invited_at = now
    cl.current_step = 0
    cl.next_action_at = None
    cl.error = None


async def mark_connected(db: AsyncSession, cl: LinkedInCampaignLead, now: datetime) -> None:
    steps = await steps_for(db, cl.campaign_id)
    cl.state = "connected"
    cl.connected_at = now
    cl.error = None
    _schedule_step(cl, steps, 1, now)


async def mark_message_sent(db: AsyncSession, cl: LinkedInCampaignLead, now: datetime) -> None:
    steps = await steps_for(db, cl.campaign_id)
    cl.state = "messaging"
    _schedule_step(cl, steps, cl.current_step + 1, now)


def mark_replied(cl: LinkedInCampaignLead, now: datetime) -> None:
    cl.state = "replied"
    cl.replied_at = now
    cl.next_action_at = None


def mark_failed(cl: LinkedInCampaignLead, error: str) -> None:
    cl.state = "failed"
    cl.error = error[:1000]
    cl.next_action_at = None


async def acceptance_outcomes(db: AsyncSession, account_id: int, now: datetime) -> list[bool]:
    """Accepted? for this account's most recent requests that are at least a week old."""
    cutoff = now - timedelta(days=planning.ACCEPT_RATE_MIN_AGE_DAYS)
    rows = (
        await db.execute(
            select(LinkedInCampaignLead.connected_at)
            .where(
                LinkedInCampaignLead.account_id == account_id,
                LinkedInCampaignLead.invited_at.is_not(None),
                LinkedInCampaignLead.invited_at <= cutoff,
            )
            .order_by(LinkedInCampaignLead.invited_at.desc())
            .limit(planning.ACCEPT_RATE_SAMPLE)
        )
    ).scalars().all()
    return [c is not None for c in rows]


def log_action(
    db: AsyncSession,
    account_id: int,
    action_type: str,
    now: datetime,
    *,
    campaign_lead_id: int | None = None,
    status: str = "done",
    error: str | None = None,
    payload: dict | None = None,
) -> LinkedInAction:
    action = LinkedInAction(
        account_id=account_id,
        campaign_lead_id=campaign_lead_id,
        action_type=action_type,
        status=status,
        scheduled_at=now,
        started_at=now,
        done_at=now if status in ("done", "failed") else None,
        error=error,
        payload=payload,
    )
    db.add(action)
    return action
