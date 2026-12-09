"""Verify an account's proxy by loading an IP lookup page through it in Chrome."""

from __future__ import annotations

import json
import logging
import os

from playwright.async_api import async_playwright

from app.database import AsyncSessionLocal
from app.linkedin.models import LinkedInAccount
from app.linkedin.worker.browser import launch_options, proxy_settings
from app.linkedin.worker.slots import browser_slot
from app.time import utcnow

log = logging.getLogger("quickly.linkedin.proxy_check")

IP_LOOKUP_URL = os.getenv("LINKEDIN_PROXY_CHECK_URL", "https://ipinfo.io/json")


async def check_account_proxy(account_id: int) -> dict:
    async with AsyncSessionLocal() as db:
        account = await db.get(LinkedInAccount, account_id)
        if account is None:
            return {"ok": False, "error": "Account not found"}

        if account.proxy_protocol == "socks5" and account.proxy_username:
            result = {
                "ok": False,
                "error": "Chrome can't use a SOCKS5 proxy with a username and password. "
                "Use the HTTP endpoint your proxy provider gives.",
            }
        else:
            result = await _lookup(account)

        account.proxy_checked_at = utcnow()
        if result["ok"]:
            account.proxy_ip = result["ip"]
            account.proxy_country = result.get("country")
            if account.status_reason and account.status_reason.startswith("Proxy"):
                account.status_reason = None
            # Match working hours to the proxy's timezone until the user picks one.
            if account.timezone == "UTC" and result.get("timezone"):
                account.timezone = result["timezone"]
        else:
            account.proxy_ip = None
            account.status_reason = result["error"]
        await db.commit()
        return result


async def _lookup(account: LinkedInAccount) -> dict:
    async with browser_slot():
        try:
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(**launch_options(), proxy=proxy_settings(account))
                try:
                    page = await browser.new_page()
                    response = await page.goto(IP_LOOKUP_URL, timeout=30_000)
                    if response is None or not response.ok:
                        status = response.status if response else "no response"
                        return {"ok": False, "error": f"Proxy check failed: IP lookup returned {status}"}
                    info = json.loads(await page.locator("body").inner_text())
                finally:
                    await browser.close()
        except Exception as exc:  # network, auth and launch errors all surface to the user
            first_line = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
            log.info("Proxy check failed for account %s: %s", account.id, first_line)
            return {"ok": False, "error": f"Proxy check failed: {first_line}"}
    return {
        "ok": True,
        "ip": info.get("ip"),
        "country": info.get("country"),
        "city": info.get("city"),
        "timezone": info.get("timezone"),
    }
