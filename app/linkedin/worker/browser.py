"""Open an account's own browser: its persistent profile, proxy and fingerprint."""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import BrowserContext, async_playwright

from app.linkedin.models import LinkedInAccount
from app.linkedin.worker.fingerprint import create_fingerprint

DATA_DIR = Path(os.getenv("LINKEDIN_DATA_DIR", "/data/linkedin"))

_LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled", "--no-first-run", "--no-default-browser-check"]


def profile_dir(account_id: int) -> Path:
    return DATA_DIR / "profiles" / str(int(account_id))


def proxy_settings(account: LinkedInAccount) -> dict:
    proxy = {"server": f"{account.proxy_protocol}://{account.proxy_host}:{account.proxy_port}"}
    if account.proxy_username:
        proxy["username"] = account.proxy_username
    if account.proxy_password:
        proxy["password"] = account.proxy_password
    return proxy


def launch_options() -> dict:
    executable = os.getenv("LINKEDIN_BROWSER_PATH") or None
    opts: dict = {
        "headless": os.getenv("LINKEDIN_HEADLESS", "1") != "0",
        "args": _LAUNCH_ARGS,
    }
    if executable:
        opts["executable_path"] = executable
    else:
        opts["channel"] = os.getenv("LINKEDIN_BROWSER_CHANNEL", "chrome")
    return opts


def ensure_fingerprint(account: LinkedInAccount) -> dict:
    if not account.fingerprint:
        account.fingerprint = create_fingerprint(account.proxy_country, account.timezone)
    return account.fingerprint


@asynccontextmanager
async def account_context(account: LinkedInAccount):
    """Yield a BrowserContext for the account; the caller must hold a browser slot."""
    fp = ensure_fingerprint(account)
    directory = profile_dir(account.id)
    directory.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        context: BrowserContext = await pw.chromium.launch_persistent_context(
            str(directory),
            **launch_options(),
            proxy=proxy_settings(account),
            user_agent=fp["user_agent"],
            viewport=fp["viewport"],
            screen=fp["viewport"],
            locale=fp["locale"],
            timezone_id=fp["timezone_id"],
        )
        try:
            await context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            if account.session_cookies:
                await context.add_cookies(json.loads(account.session_cookies))
            yield context
        finally:
            await context.close()
