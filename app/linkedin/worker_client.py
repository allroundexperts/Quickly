"""Calls from the API to the LinkedIn worker."""

from __future__ import annotations

import os

import httpx

from app.linkedin import tokens

WORKER_URL = os.getenv("LINKEDIN_WORKER_URL", "http://linkedin-worker:8100").rstrip("/")


class WorkerUnavailable(Exception):
    pass


async def call_worker(path: str, payload: dict, timeout: float = 90.0) -> dict:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            res = await client.post(
                f"{WORKER_URL}{path}",
                json=payload,
                headers={"Authorization": f"Bearer {tokens.internal_token()}"},
            )
    except httpx.HTTPError as exc:
        raise WorkerUnavailable(f"Couldn't reach the LinkedIn worker at {WORKER_URL}: {exc}") from exc
    if res.status_code != 200:
        raise WorkerUnavailable(f"LinkedIn worker returned HTTP {res.status_code}")
    return res.json()
