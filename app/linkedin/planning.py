"""Pure scheduling rules for LinkedIn outreach (no database, no browser).

Everything that decides *how much* and *when* an account may act lives here so it can
be unit tested: working hours, rest days, warmup, daily volume jitter, delays between
actions, templates and the acceptance-rate guard.
"""

from __future__ import annotations

import hashlib
import os
import random
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

WARMUP_START = 5  # connection requests on warmup day 1
WARMUP_STEP = 2  # added each day until the daily cap
DAILY_JITTER = 0.2  # daily volume varies by up to ±20 %
MIN_ACCEPT_RATE = 0.20  # auto-pause below this…
ACCEPT_RATE_SAMPLE = 25  # …over the last 25 requests…
ACCEPT_RATE_MIN_AGE_DAYS = 7  # …that have had a week to be accepted
NOTE_MAX_CHARS = 300
MESSAGE_MAX_CHARS = 8000


def _seed(*parts) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def local_now(tz: str, now_utc: datetime) -> datetime:
    """Naive UTC → aware datetime in the account's timezone."""
    return now_utc.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(tz))


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def is_rest_day(account_id: int, day: date) -> bool:
    """One random day per ISO week is a rest day with no outreach."""
    year, week, weekday = day.isocalendar()
    return (_seed("rest", account_id, year, week) % 7) == (weekday - 1)


def day_window(account, day: date) -> tuple[int, int]:
    """Working window in local minutes for *day*, with the start shifted 0–60 minutes."""
    start, end = _minutes(account.work_start), _minutes(account.work_end)
    shift = _seed("start", account.id, day.isoformat()) % 61
    return min(start + shift, end - 30), end


def is_working_time(account, now_utc: datetime) -> bool:
    local = local_now(account.timezone, now_utc)
    day = local.date()
    if local.weekday() not in (account.work_days or []):
        return False
    if is_rest_day(account.id, day):
        return False
    start, end = day_window(account, day)
    minute = local.hour * 60 + local.minute
    return start <= minute < end


def minutes_left_today(account, now_utc: datetime) -> int:
    local = local_now(account.timezone, now_utc)
    _, end = day_window(account, local.date())
    return max(0, end - (local.hour * 60 + local.minute))


def warmup_cap(account, now_utc: datetime) -> int:
    if not account.warmup_enabled or account.warmup_started_at is None:
        return account.daily_invite_cap
    days = max(0, (now_utc - account.warmup_started_at).days)
    return min(account.daily_invite_cap, WARMUP_START + WARMUP_STEP * days)


def jittered(cap: int, account_id: int, day: date, kind: str) -> int:
    """The day's target: the cap varied by up to ±20 %, the same all day."""
    if cap <= 0:
        return 0
    factor = 1 + ((_seed(kind, account_id, day.isoformat()) % 1000) / 1000 * 2 - 1) * DAILY_JITTER
    return max(1, min(cap, round(cap * factor)))


def invite_budget(account, now_utc: datetime, sent_today: int, sent_this_week: int) -> int:
    day = local_now(account.timezone, now_utc).date()
    target = jittered(warmup_cap(account, now_utc), account.id, day, "invite")
    return max(0, min(target - sent_today, account.weekly_invite_cap - sent_this_week))


def message_budget(account, now_utc: datetime, sent_today: int) -> int:
    day = local_now(account.timezone, now_utc).date()
    return max(0, jittered(account.daily_message_cap, account.id, day, "message") - sent_today)


def local_day_start_utc(tz: str, now_utc: datetime) -> datetime:
    """Midnight of the account's local day, as naive UTC (for "sent today" queries)."""
    local = local_now(tz, now_utc)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


def action_delay_seconds(rng: random.Random | None = None) -> float:
    """Pause between actions: mostly 45–150 s, sometimes a longer break.

    ``LINKEDIN_TIME_SCALE`` shrinks it for local tests only.
    """
    rng = rng or random.SystemRandom()
    scale = float(os.getenv("LINKEDIN_TIME_SCALE", "1") or 1)
    if rng.random() < 0.1:
        return rng.uniform(240, 600) * scale
    # Triangular, skewed towards the short end, so pauses never look evenly spaced.
    return rng.triangular(45, 150, 70) * scale


def session_batch_size(rng: random.Random | None = None) -> int:
    """Outreach actions in one browser session."""
    rng = rng or random.SystemRandom()
    return rng.randint(3, 6)


def next_session_at(account, now_utc: datetime, budget_left: int, rng: random.Random | None = None) -> datetime:
    """When the account should open its browser again.

    Spreads the remaining budget over the remaining working minutes, with randomness,
    so the day ends up as 2–6 sessions at irregular times.
    """
    rng = rng or random.SystemRandom()
    left = minutes_left_today(account, now_utc)
    if budget_left <= 0 or left <= 30:
        # Tomorrow: the planner waits until working time anyway; recheck in a while.
        return now_utc + timedelta(minutes=rng.uniform(60, 120))
    sessions_needed = max(1, -(-budget_left // 4))  # ~4 actions per session
    gap = left / (sessions_needed + 1)
    return now_utc + timedelta(minutes=max(20.0, rng.uniform(0.6, 1.4) * gap))


def acceptance_too_low(outcomes: list[bool]) -> bool:
    """*outcomes*: accepted? for the most recent requests at least a week old."""
    if len(outcomes) < ACCEPT_RATE_SAMPLE:
        return False
    recent = outcomes[:ACCEPT_RATE_SAMPLE]
    return sum(recent) / len(recent) < MIN_ACCEPT_RATE


_VAR = re.compile(r"\{\{\s*([A-Za-z0-9_ \-]+?)\s*\}\}")


def render(template: str | None, lead) -> str:
    """Fill ``{{first_name}}``, ``{{last_name}}``, ``{{company}}``, ``{{title}}`` and custom fields.

    Custom fields match case-insensitively, with spaces, dashes and underscores treated
    alike. Unknown variables become empty and the spacing is tidied.
    """
    if not template:
        return ""
    custom = {re.sub(r"[\s\-_]+", "_", k.strip().lower()): v for k, v in (lead.custom_data or {}).items()}
    known = {
        "first_name": lead.first_name or "",
        "last_name": lead.last_name or "",
        "company": lead.company or "",
        "title": lead.title or "",
    }

    def sub(m: re.Match) -> str:
        key = re.sub(r"[\s\-_]+", "_", m.group(1).strip().lower())
        return str(known.get(key, custom.get(key, "")))

    text = _VAR.sub(sub, template)
    text = re.sub(r"[ \t]+([,.!?])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()
