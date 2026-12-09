"""The LinkedIn outreach engine: decides when each account works, then works it.

Every minute the planner looks at active accounts. An account opens its browser only
inside its working hours, not on its weekly rest day, when its next random session time
has come and a browser slot is free. A session is a short, human-paced visit: some feed
browsing, an accept check, a few due follow-up messages and a few connection requests,
with random pauses. Then the browser closes and the next session is set for later.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
from datetime import datetime, timedelta

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.linkedin import campaign_logic as logic
from app.linkedin import planning
from app.linkedin.models import (
    ACCOUNT_ACTIVE,
    ACCOUNT_NEEDS_RELOGIN,
    ACCOUNT_PAUSED,
    ACCOUNT_RESTRICTED,
    LinkedInAccount,
)
from app.linkedin.worker import linkedin_ui as ui
from app.linkedin.worker.browser import account_context
from app.linkedin.worker.slots import browser_slot
from app.time import utcnow

log = logging.getLogger("quickly.linkedin.engine")
_rng = random.SystemRandom()

TICK_SECONDS = 60
ACCEPT_CHECK_HOURS = (2.0, 4.0)


class Engine:
    def __init__(self) -> None:
        self.next_session: dict[int, datetime] = {}
        self.last_accept_check: dict[int, datetime] = {}
        self.running: set[int] = set()
        self._tasks: set[asyncio.Task] = set()
        self._stopped = asyncio.Event()

    # -- planner -------------------------------------------------------------

    async def run_forever(self) -> None:
        log.info("LinkedIn engine started")
        while not self._stopped.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("Engine tick failed")
            try:
                await asyncio.wait_for(self._stopped.wait(), timeout=TICK_SECONDS)
            except asyncio.TimeoutError:
                pass

    def stop(self) -> None:
        self._stopped.set()
        for t in self._tasks:
            t.cancel()

    async def tick(self) -> None:
        now = utcnow()
        async with AsyncSessionLocal() as db:
            accounts = (
                await db.execute(select(LinkedInAccount).where(LinkedInAccount.status == ACCOUNT_ACTIVE))
            ).scalars().all()
            for account in accounts:
                if account.id in self.running or not account.session_cookies:
                    continue
                if not planning.is_working_time(account, now):
                    continue
                due = self.next_session.get(account.id)
                if due is None:
                    # First look today (or after a restart): start at a random point
                    # soon, so accounts never all start together.
                    self.next_session[account.id] = now + timedelta(minutes=_rng.uniform(1, 40))
                    continue
                if now < due:
                    continue
                if not await self._has_work(db, account, now):
                    self.next_session[account.id] = now + timedelta(minutes=_rng.uniform(45, 120))
                    continue
                self._spawn(account.id)

    async def _has_work(self, db, account: LinkedInAccount, now: datetime) -> bool:
        b = await logic.budgets(db, account, now)
        if b["message_budget"] > 0 and await logic.due_messages(db, account, now, 1):
            return True
        if self._accept_check_due(account.id, now) and await logic.invited_leads(db, account):
            return True
        return b["invite_budget"] > 0 and await _queued_exists(db, account)

    def _accept_check_due(self, account_id: int, now: datetime) -> bool:
        last = self.last_accept_check.get(account_id)
        return last is None or now - last >= timedelta(hours=_rng.uniform(*ACCEPT_CHECK_HOURS))

    def _spawn(self, account_id: int) -> None:
        self.running.add(account_id)
        task = asyncio.create_task(self._session_guarded(account_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _session_guarded(self, account_id: int) -> None:
        try:
            async with browser_slot():
                await run_session(self, account_id)
        except Exception:
            log.exception("Session for account %s crashed", account_id)
            self.next_session[account_id] = utcnow() + timedelta(minutes=_rng.uniform(30, 60))
        finally:
            self.running.discard(account_id)


async def _queued_exists(db, account: LinkedInAccount) -> bool:
    from sqlalchemy import and_, or_

    from app.linkedin.models import LinkedInCampaign, LinkedInCampaignAccount, LinkedInCampaignLead

    row = (
        await db.execute(
            select(LinkedInCampaignLead.id)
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
            .limit(1)
        )
    ).first()
    return row is not None


# -- one browser session ----------------------------------------------------


async def run_session(engine: Engine, account_id: int) -> None:
    async with AsyncSessionLocal() as db:
        account = await db.get(LinkedInAccount, account_id)
        if account is None or account.status != ACCOUNT_ACTIVE:
            return
        now = utcnow()
        b = await logic.budgets(db, account, now)
        batch = planning.session_batch_size()
        log.info("Account %s session: budgets %s, batch %s", account_id, b, batch)

        try:
            async with account_context(account) as context:
                page = context.pages[0] if context.pages else await context.new_page()
                await ui.warm_up_browse(page)

                if await logic.invited_leads(db, account) and engine._accept_check_due(account_id, now):
                    await _check_accepts(db, account, page)
                    engine.last_accept_check[account_id] = utcnow()
                    await _between_actions()

                done = 0
                messages = await logic.due_messages(db, account, utcnow(), min(batch, b["message_budget"]))
                for cl in messages:
                    await _message_lead(db, account, page, cl)
                    done += 1
                    await _between_actions()

                invites_left = min(max(1, batch - done), b["invite_budget"])
                for cl in await logic.pick_invites(db, account, invites_left):
                    await db.commit()
                    await _invite_lead(db, account, page, cl)
                    await _between_actions()

                if _rng.random() < 0.5:
                    await ui.warm_up_browse(page)

                # Keep the saved session fresh (LinkedIn rotates cookies).
                cookies = [c for c in await context.cookies() if "linkedin.com" in c.get("domain", "")]
                if any(c["name"] == "li_at" for c in cookies):
                    account.session_cookies = json.dumps(cookies)
                    account.session_saved_at = utcnow()
        except ui.SessionExpired as exc:
            _stop_account(account, ACCOUNT_NEEDS_RELOGIN, str(exc))
        except ui.Checkpoint as exc:
            _stop_account(account, ACCOUNT_RESTRICTED, str(exc))
        except ui.InviteLimitReached as exc:
            account.status_reason = f"{exc}. Requests resume next week."
            engine.next_session[account_id] = utcnow() + timedelta(hours=_rng.uniform(20, 28))
        finally:
            await _acceptance_guard(db, account)
            pushed = engine.next_session.get(account_id)
            if account.status == ACCOUNT_ACTIVE and (pushed is None or pushed <= utcnow()):
                fresh = await logic.budgets(db, account, utcnow())
                engine.next_session[account_id] = planning.next_session_at(
                    account, utcnow(), fresh["invite_budget"] + fresh["message_budget"]
                )
            await db.commit()


def _stop_account(account: LinkedInAccount, status: str, reason: str) -> None:
    log.warning("Account %s stopped: %s", account.id, reason)
    account.status = status
    account.status_reason = reason
    _notify(f"LinkedIn account {account.name} stopped", reason)


def _notify(title: str, message: str) -> None:
    """Best-effort in-app notification in Quickly's notifications feed."""

    async def _send():
        try:
            from app.notifications import dispatch_notification

            async with AsyncSessionLocal() as db:
                await dispatch_notification(db, "linkedin.account", {"title": title, "message": message})
                await db.commit()
        except Exception:
            log.debug("Could not create notification", exc_info=True)

    asyncio.ensure_future(_send())


async def _between_actions() -> None:
    await asyncio.sleep(planning.action_delay_seconds())


async def _acceptance_guard(db, account: LinkedInAccount) -> None:
    if account.status != ACCOUNT_ACTIVE:
        return
    outcomes = await logic.acceptance_outcomes(db, account.id, utcnow())
    if planning.acceptance_too_low(outcomes):
        account.status = ACCOUNT_PAUSED
        rate = round(100 * sum(outcomes) / len(outcomes))
        account.status_reason = (
            f"Paused automatically: only {rate}% of the last {len(outcomes)} connection requests were accepted. "
            "Low acceptance gets accounts restricted. Review targeting and notes, then resume."
        )
        _notify(f"LinkedIn account {account.name} paused", account.status_reason)


async def _check_accepts(db, account: LinkedInAccount, page) -> None:
    connections = await ui.recent_connections(page)
    found = 0
    for cl in await logic.invited_leads(db, account):
        if cl.lead.profile_url in connections:
            await logic.mark_connected(db, cl, utcnow())
            found += 1
    logic.log_action(db, account.id, "check_accepts", utcnow(), payload={"accepted": found, "seen": len(connections)})
    await db.commit()


async def _invite_lead(db, account: LinkedInAccount, page, cl) -> None:
    now = utcnow()
    try:
        await ui.open_profile(page, cl.lead.profile_url)
        state = await ui.profile_state(page)
        if state == "connected":
            await logic.mark_connected(db, cl, now)
            logic.log_action(db, account.id, "invite", now, campaign_lead_id=cl.id, status="cancelled",
                             payload={"reason": "already connected"})
        elif state == "pending":
            await logic.mark_invited(db, cl, now)
            logic.log_action(db, account.id, "invite", now, campaign_lead_id=cl.id, status="cancelled",
                             payload={"reason": "request already pending"})
        elif state == "can_connect":
            steps = await logic.steps_for(db, cl.campaign_id)
            note = planning.render(steps[0].body if steps else "", cl.lead)[: planning.NOTE_MAX_CHARS]
            await ui.send_invite(page, note)
            await logic.mark_invited(db, cl, utcnow())
            logic.log_action(db, account.id, "invite", utcnow(), campaign_lead_id=cl.id,
                             payload={"note": bool(note)})
        else:
            raise ui.ActionFailed("No Connect button on this profile")
    except ui.ActionFailed as exc:
        shot = await ui.debug_shot(page, account.id, "invite")
        logic.mark_failed(cl, str(exc))
        logic.log_action(db, account.id, "invite", utcnow(), campaign_lead_id=cl.id, status="failed",
                         error=str(exc), payload={"screenshot": shot})
    except (ui.SessionExpired, ui.Checkpoint, ui.InviteLimitReached):
        cl.state = "queued"  # not this lead's fault; try again later
        await db.commit()
        raise
    except Exception as exc:
        shot = await ui.debug_shot(page, account.id, "invite-error")
        cl.state = "queued"
        logic.log_action(db, account.id, "invite", utcnow(), campaign_lead_id=cl.id, status="failed",
                         error=f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}",
                         payload={"screenshot": shot})
    await db.commit()


async def _message_lead(db, account: LinkedInAccount, page, cl) -> None:
    try:
        await ui.open_profile(page, cl.lead.profile_url)
        box = await ui.open_message_box(page)
        replied = await ui.lead_replied(page, cl.lead.profile_url)
        if replied:
            logic.mark_replied(cl, utcnow())
            logic.log_action(db, account.id, "message", utcnow(), campaign_lead_id=cl.id, status="cancelled",
                             payload={"reason": "lead replied"})
            await ui.close_overlays(page)
        else:
            steps = await logic.steps_for(db, cl.campaign_id)
            if cl.current_step >= len(steps):
                cl.state = "finished"
                cl.next_action_at = None
            else:
                text = planning.render(steps[cl.current_step].body, cl.lead)
                await ui.send_message(page, box, text)
                step = cl.current_step
                await logic.mark_message_sent(db, cl, utcnow())
                logic.log_action(db, account.id, "message", utcnow(), campaign_lead_id=cl.id,
                                 payload={"step": step, "chars": len(text)})
    except ui.ActionFailed as exc:
        shot = await ui.debug_shot(page, account.id, "message")
        logic.mark_failed(cl, str(exc))
        logic.log_action(db, account.id, "message", utcnow(), campaign_lead_id=cl.id, status="failed",
                         error=str(exc), payload={"screenshot": shot})
    except (ui.SessionExpired, ui.Checkpoint):
        raise
    except Exception as exc:
        shot = await ui.debug_shot(page, account.id, "message-error")
        # Retry this step in a few hours rather than dropping the lead.
        cl.next_action_at = utcnow() + timedelta(hours=_rng.uniform(3, 6))
        logic.log_action(db, account.id, "message", utcnow(), campaign_lead_id=cl.id, status="failed",
                         error=f"{type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}",
                         payload={"screenshot": shot})
    await db.commit()


engine = Engine()


def engine_enabled() -> bool:
    return os.getenv("LINKEDIN_ENGINE", "1") != "0"
