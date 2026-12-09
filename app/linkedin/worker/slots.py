"""Global limit on open browsers, so only a few accounts are active at any moment."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager

MAX_BROWSERS = max(1, int(os.getenv("LINKEDIN_MAX_BROWSERS", "3")))
_sem = asyncio.Semaphore(MAX_BROWSERS)
_in_use = 0


@asynccontextmanager
async def browser_slot():
    global _in_use
    async with _sem:
        _in_use += 1
        try:
            yield
        finally:
            _in_use -= 1


def slot_stats() -> dict:
    return {"max": MAX_BROWSERS, "in_use": _in_use}
