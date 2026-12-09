"""Everything that touches LinkedIn's web pages.

LinkedIn changes its markup often, so all selectors live in this one file. Each helper
prefers accessible names (button labels, roles) over CSS classes, and every failure
saves a screenshot under ``$LINKEDIN_DATA_DIR/debug`` so a broken selector can be fixed
quickly.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re

from playwright.async_api import Locator, Page

from app.linkedin.leads_import import normalize_profile_url
from app.linkedin.worker.browser import DATA_DIR
from app.time import utcnow

log = logging.getLogger("quickly.linkedin.ui")

BASE = "https://www.linkedin.com"
# Test-only overrides: point at a fake LinkedIn and shrink every wait.
_TEST_BASE = os.getenv("LINKEDIN_TEST_BASE_URL", "").rstrip("/")
TIME_SCALE = float(os.getenv("LINKEDIN_TIME_SCALE", "1") or 1)
_rng = random.SystemRandom()


def _canonical(url: str) -> str:
    return BASE + url[len(_TEST_BASE):] if _TEST_BASE and url.startswith(_TEST_BASE) else url


def _url(url: str) -> str:
    return _TEST_BASE + url[len(BASE):] if _TEST_BASE and url.startswith(BASE) else url


class SessionExpired(Exception):
    """LinkedIn sent us to a login page: the saved cookies no longer work."""


class Checkpoint(Exception):
    """LinkedIn showed a security checkpoint or restriction: stop this account."""


class InviteLimitReached(Exception):
    """LinkedIn says the weekly invitation limit is reached."""


class ActionFailed(Exception):
    """This lead can't be processed (no Connect button, email required, …)."""


# ---------------------------------------------------------------------------
# Human-like primitives
# ---------------------------------------------------------------------------


async def pause(low: float = 0.6, high: float = 2.2) -> None:
    await asyncio.sleep(_rng.uniform(low, high) * TIME_SCALE)


async def human_scroll(page: Page, steps: int | None = None) -> None:
    for _ in range(steps or _rng.randint(2, 5)):
        await page.mouse.wheel(0, _rng.randint(180, 620))
        await pause(0.4, 1.6)
    if _rng.random() < 0.4:
        await page.mouse.wheel(0, -_rng.randint(100, 400))
        await pause(0.3, 1.0)


async def human_click(locator: Locator) -> None:
    """Move to the element along a curved path, hesitate, then click."""
    await locator.scroll_into_view_if_needed(timeout=10_000)
    box = await locator.bounding_box()
    page = locator.page
    if box:
        x = box["x"] + box["width"] * _rng.uniform(0.3, 0.7)
        y = box["y"] + box["height"] * _rng.uniform(0.3, 0.7)
        await page.mouse.move(x + _rng.uniform(-120, 120), y + _rng.uniform(-80, 80), steps=_rng.randint(4, 10))
        await page.mouse.move(x, y, steps=_rng.randint(8, 20))
        await pause(0.15, 0.6)
        await page.mouse.click(x, y)
    else:
        await locator.click()
    await pause()


async def human_type(page: Page, text: str) -> None:
    """Type with uneven per-key delays and the odd pause; Shift+Enter for line breaks."""
    for i, line in enumerate(text.split("\n")):
        if i:
            await page.keyboard.press("Shift+Enter")
        for ch in line:
            await page.keyboard.type(ch, delay=_rng.uniform(35, 140) * TIME_SCALE)
            if ch in ".,!?" and _rng.random() < 0.5:
                await pause(0.2, 0.9)
            elif _rng.random() < 0.02:
                await pause(0.5, 1.8)


async def debug_shot(page: Page, account_id: int, label: str) -> str | None:
    try:
        folder = DATA_DIR / "debug"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{account_id}-{utcnow():%Y%m%d-%H%M%S}-{re.sub(r'[^a-z0-9]+', '-', label.lower())[:40]}.png"
        await page.screenshot(path=str(path))
        return str(path)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Navigation and guards
# ---------------------------------------------------------------------------

_LOGIN = re.compile(r"/(login|authwall|uas/login|signup)", re.I)
_CHECKPOINT = re.compile(r"/checkpoint", re.I)
_RESTRICTED_TEXT = re.compile(r"(your account (has been|is) (temporarily )?restricted|we've restricted your account)", re.I)


async def guard(page: Page) -> None:
    url = page.url
    if _CHECKPOINT.search(url):
        raise Checkpoint("LinkedIn showed a security checkpoint. Sign in again from the dashboard to clear it.")
    if _LOGIN.search(url):
        raise SessionExpired("LinkedIn signed this account out. Sign in again from the dashboard.")
    try:
        body = await page.locator("body").inner_text(timeout=3000)
    except Exception:
        return
    if _RESTRICTED_TEXT.search(body[:5000]):
        raise Checkpoint("LinkedIn says this account is restricted. Automation is stopped for it.")


async def goto(page: Page, url: str) -> None:
    await page.goto(_url(url), wait_until="domcontentloaded", timeout=60_000)
    await pause(1.5, 4.0)
    await guard(page)


async def warm_up_browse(page: Page) -> None:
    """Look like a person opening LinkedIn: the feed, some scrolling, maybe notifications."""
    await goto(page, f"{BASE}/feed/")
    await human_scroll(page)
    if _rng.random() < 0.3:
        await goto(page, f"{BASE}/notifications/")
        await human_scroll(page, 2)


# ---------------------------------------------------------------------------
# Profiles and connection requests
# ---------------------------------------------------------------------------


def _top_card(page: Page) -> Locator:
    return page.locator("main section").first


async def _visible(locator: Locator) -> bool:
    try:
        return await locator.first.is_visible(timeout=1500)
    except Exception:
        return False


async def open_profile(page: Page, url: str) -> None:
    await goto(page, url)
    try:
        await page.locator("main h1").first.wait_for(timeout=15_000)
    except Exception:
        raise ActionFailed("Profile page didn't load (removed or private profile?)")
    await pause(1.0, 3.0)
    if _rng.random() < 0.6:
        await human_scroll(page, _rng.randint(1, 3))
        await page.mouse.wheel(0, -2000)
        await pause(0.5, 1.2)


async def profile_state(page: Page) -> str:
    """``connected``, ``pending``, ``can_connect`` or ``unknown`` for the open profile."""
    card = _top_card(page)
    if await _visible(card.get_by_role("button", name=re.compile(r"^Pending", re.I))):
        return "pending"
    if await _visible(card.get_by_role("button", name=re.compile(r"Invite .* to connect|^Connect$", re.I))):
        return "can_connect"
    try:
        text = await card.inner_text(timeout=3000)
    except Exception:
        text = ""
    if re.search(r"·\s*1st\b", text):
        return "connected"
    # Connect is often hidden under "More".
    more = card.get_by_role("button", name=re.compile(r"^More", re.I))
    if await _visible(more):
        await human_click(more.first)
        menu_connect = page.get_by_role("button", name=re.compile(r"Invite .* to connect|^Connect$", re.I))
        menu_connect = menu_connect.or_(page.locator("[role=menu] [aria-label*='to connect']"))
        found = await _visible(menu_connect)
        await page.keyboard.press("Escape")
        await pause(0.3, 0.8)
        if found:
            return "can_connect"
    return "unknown"


async def send_invite(page: Page, note: str) -> None:
    card = _top_card(page)
    connect = card.get_by_role("button", name=re.compile(r"Invite .* to connect|^Connect$", re.I))
    if await _visible(connect):
        await human_click(connect.first)
    else:
        await human_click(card.get_by_role("button", name=re.compile(r"^More", re.I)).first)
        item = page.locator("[role=menu] [aria-label*='to connect'], [role=menu] [role=button]:has-text('Connect')")
        await human_click(item.first)

    dialog = page.get_by_role("dialog")
    await dialog.first.wait_for(timeout=10_000)
    text = (await dialog.first.inner_text()).lower()
    if "weekly invitation limit" in text or "reached the weekly" in text:
        await page.keyboard.press("Escape")
        raise InviteLimitReached("LinkedIn's weekly invitation limit is reached")
    if "email" in text and "know" in text:
        await page.keyboard.press("Escape")
        raise ActionFailed("LinkedIn asks for this person's email address to connect")

    if note:
        add_note = dialog.get_by_role("button", name=re.compile(r"Add a note", re.I))
        if await _visible(add_note):
            await human_click(add_note.first)
            box = page.locator("textarea[name='message'], textarea#custom-message").first
            await box.wait_for(timeout=10_000)
            await box.click()
            await human_type(page, note[:300])
            await pause(0.8, 2.0)
            send = dialog.get_by_role("button", name=re.compile(r"^Send", re.I))
        else:
            # Free accounts sometimes can't add notes; send without one.
            send = dialog.get_by_role("button", name=re.compile(r"Send without a note|^Send", re.I))
    else:
        send = dialog.get_by_role("button", name=re.compile(r"Send without a note|^Send", re.I))
    await human_click(send.first)
    await pause(1.5, 3.0)
    if await _visible(page.get_by_text(re.compile(r"weekly invitation limit", re.I))):
        await page.keyboard.press("Escape")
        raise InviteLimitReached("LinkedIn's weekly invitation limit is reached")


# ---------------------------------------------------------------------------
# Messaging
# ---------------------------------------------------------------------------


async def close_overlays(page: Page) -> None:
    for btn in await page.locator("button[aria-label^='Close your conversation'], .msg-overlay-bubble-header__control--close").all():
        try:
            await btn.click(timeout=2000)
        except Exception:
            pass


async def open_message_box(page: Page) -> Locator:
    await close_overlays(page)
    card = _top_card(page)
    button = card.get_by_role("button", name=re.compile(r"^Message", re.I)).or_(
        card.get_by_role("link", name=re.compile(r"^Message", re.I))
    )
    if not await _visible(button):
        raise ActionFailed("No Message button on the profile (not connected?)")
    await human_click(button.first)
    box = page.locator("div.msg-form__contenteditable[contenteditable='true'], div[role='textbox'][contenteditable='true']").last
    await box.wait_for(timeout=15_000)
    await pause(1.0, 2.5)
    return box


async def lead_replied(page: Page, lead_url: str) -> bool | None:
    """Did the open conversation's last message come from the lead? None if unknown."""
    groups = page.locator(".msg-s-message-list__event, li.msg-s-message-list__event")
    count = await groups.count()
    if count == 0:
        return False
    slug = (normalize_profile_url(lead_url) or "").rsplit("/", 1)[-1]
    # Walk back to the newest event that names its sender.
    for i in range(count - 1, max(-1, count - 8), -1):
        links = groups.nth(i).locator("a[href*='/in/']")
        if await links.count():
            href = await links.first.get_attribute("href") or ""
            sender = (normalize_profile_url(BASE + href if href.startswith("/") else _canonical(href)) or "").rsplit("/", 1)[-1]
            if sender:
                return sender == slug
    return None


async def send_message(page: Page, box: Locator, text: str) -> None:
    await box.click()
    await human_type(page, text)
    await pause(1.0, 2.5)
    send = page.locator("button.msg-form__send-button, button.msg-form__send-btn").last
    if await _visible(send):
        await human_click(send)
    else:
        await page.keyboard.press("Enter")
    await pause(1.5, 3.0)
    await close_overlays(page)


# ---------------------------------------------------------------------------
# Accepted requests
# ---------------------------------------------------------------------------


async def recent_connections(page: Page, scrolls: int = 4) -> set[str]:
    """Normalized profile URLs of the newest connections (sorted by recently added)."""
    await goto(page, f"{BASE}/mynetwork/invite-connect/connections/")
    await pause(2.0, 4.0)
    for _ in range(scrolls):
        await human_scroll(page, 2)
    urls: set[str] = set()
    for href in await page.locator("main a[href*='/in/']").evaluate_all("els => els.map(e => e.href)"):
        url = normalize_profile_url(_canonical(href))
        if url:
            urls.add(url)
    return urls
