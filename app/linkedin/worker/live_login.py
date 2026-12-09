"""Stream an account's own browser to the dashboard so the user signs in themselves.

The browser runs through the account's proxy with its fixed fingerprint, so LinkedIn
sees the same device at login as it will during outreach. The user handles the
password and any 2FA or checkpoint. Only the resulting cookies are saved, encrypted.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re

from fastapi import WebSocket, WebSocketDisconnect

from app.database import AsyncSessionLocal
from app.linkedin.models import ACCOUNT_ACTIVE, LinkedInAccount
from app.linkedin.worker.browser import account_context, ensure_fingerprint
from app.linkedin.worker.slots import browser_slot
from app.time import utcnow

log = logging.getLogger("quickly.linkedin.live_login")

LOGIN_URL = os.getenv("LINKEDIN_LOGIN_URL", "https://www.linkedin.com/login")
LOGIN_TIMEOUT_SECONDS = 10 * 60
_AUTH_PAGE = re.compile(r"/(login|checkpoint|uas|authwall)")
ALLOWED_KEYS = {
    "Enter", "Backspace", "Tab", "Escape", "Delete",
    "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End",
}

# One live login per account; a new one replaces the old.
_active: dict[int, asyncio.Event] = {}


async def _send(ws: WebSocket, msg: dict) -> None:
    try:
        await ws.send_text(json.dumps(msg))
    except Exception:
        pass


async def run_live_login(ws: WebSocket, account_id: int) -> None:
    previous = _active.get(account_id)
    if previous:
        previous.set()
    stop = asyncio.Event()
    _active[account_id] = stop
    try:
        await _send(ws, {"t": "status", "message": "Waiting for a free browser slot…"})
        async with browser_slot():
            if stop.is_set():
                return
            await _run(ws, account_id, stop)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        log.exception("Live login failed for account %s", account_id)
        first = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        await _send(ws, {"t": "error", "message": f"Login browser failed: {first}"})
    finally:
        if _active.get(account_id) is stop:
            _active.pop(account_id, None)
        try:
            await ws.close()
        except Exception:
            pass


async def _run(ws: WebSocket, account_id: int, stop: asyncio.Event) -> None:
    async with AsyncSessionLocal() as db:
        account = await db.get(LinkedInAccount, account_id)
        if account is None:
            await _send(ws, {"t": "error", "message": "Account not found."})
            return
        fingerprint = ensure_fingerprint(account)
        await db.commit()

    await _send(ws, {"t": "status", "message": "Opening LinkedIn through the account's proxy…"})
    async with account_context(account) as context:
        page = context.pages[0] if context.pages else await context.new_page()
        await _send(ws, {"t": "viewport", **fingerprint["viewport"]})

        cdp = await context.new_cdp_session(page)

        def on_frame(frame: dict) -> None:
            asyncio.ensure_future(_send(ws, {"t": "frame", "data": frame["data"]}))
            asyncio.ensure_future(cdp.send("Page.screencastFrameAck", {"sessionId": frame["sessionId"]}))

        cdp.on("Page.screencastFrame", on_frame)
        await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 60, "everyNthFrame": 1})

        try:
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)
        except Exception as exc:
            first = str(exc).strip().splitlines()[0]
            await _send(ws, {"t": "status", "message": f"LinkedIn didn't load ({first}). Try Reload page."})
        else:
            await _send(ws, {"t": "status", "message": "Sign in to LinkedIn below. Complete any verification it asks for."})

        input_task = asyncio.create_task(_pump_input(ws, page))
        deadline = asyncio.get_running_loop().time() + LOGIN_TIMEOUT_SECONDS
        try:
            while not stop.is_set() and not input_task.done():
                if asyncio.get_running_loop().time() > deadline:
                    await _send(ws, {"t": "error", "message": "Login timed out after 10 minutes."})
                    return
                if await _logged_in(context, page):
                    cookies = [c for c in await context.cookies() if "linkedin.com" in c.get("domain", "")]
                    await _save_session(account_id, cookies)
                    await _send(ws, {"t": "done"})
                    return
                await asyncio.sleep(2)
            if stop.is_set():
                await _send(ws, {"t": "error", "message": "Another login window was opened for this account."})
        finally:
            input_task.cancel()
            try:
                await cdp.send("Page.stopScreencast")
            except Exception:
                pass


async def _logged_in(context, page) -> bool:
    cookies = await context.cookies("https://www.linkedin.com")
    has_session = any(c["name"] == "li_at" and c["value"] for c in cookies)
    return has_session and not _AUTH_PAGE.search(page.url)


async def _save_session(account_id: int, cookies: list[dict]) -> None:
    async with AsyncSessionLocal() as db:
        account = await db.get(LinkedInAccount, account_id)
        if account is None:
            return
        account.session_cookies = json.dumps(cookies)
        account.session_saved_at = utcnow()
        account.status = ACCOUNT_ACTIVE
        account.status_reason = None
        if account.warmup_started_at is None:
            account.warmup_started_at = utcnow()
        await db.commit()


async def _pump_input(ws: WebSocket, page) -> None:
    """Replay the dashboard's mouse and keyboard events in the remote page."""
    while True:
        raw = await ws.receive_text()
        try:
            msg = json.loads(raw)
            t = msg.get("t")
            if t == "move":
                await page.mouse.move(float(msg["x"]), float(msg["y"]))
            elif t in ("down", "up"):
                await page.mouse.move(float(msg["x"]), float(msg["y"]))
                button = msg.get("button") if msg.get("button") in ("left", "right", "middle") else "left"
                await (page.mouse.down if t == "down" else page.mouse.up)(button=button)
            elif t == "wheel":
                await page.mouse.wheel(float(msg.get("dx", 0)), float(msg.get("dy", 0)))
            elif t == "key" and msg.get("key") in ALLOWED_KEYS:
                await page.keyboard.press(msg["key"])
            elif t == "text":
                await page.keyboard.insert_text(str(msg.get("text", ""))[:500])
            elif t == "reload":
                await page.goto(LOGIN_URL if "linkedin.com" not in page.url else page.url, wait_until="domcontentloaded")
        except WebSocketDisconnect:
            raise
        except Exception:
            log.debug("Ignored live-login input", exc_info=True)
