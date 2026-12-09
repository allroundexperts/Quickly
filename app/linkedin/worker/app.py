"""FastAPI app for the LinkedIn worker process.

Endpoints:
- ``GET /health``: liveness and browser-slot usage.
- ``POST /internal/proxy-check`` and ``/internal/delete-profile``: called by the API
  with a short-lived internal token.
- ``WS /api/linkedin/live-login?token=…``: the dashboard's live login view. Caddy
  (or the Vite dev proxy) routes this path here; the token is minted by the API.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, WebSocket
from pydantic import BaseModel

from app.linkedin import tokens
from app.linkedin.worker.browser import profile_dir
from app.linkedin.worker.engine import engine, engine_enabled
from app.linkedin.worker.live_login import run_live_login
from app.linkedin.worker.proxy_check import check_account_proxy
from app.linkedin.worker.slots import slot_stats

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
log = logging.getLogger("quickly.linkedin.worker")


async def _load_shared_settings() -> None:
    """Create tables if needed and load Quickly's signing and encryption keys.

    Retries because the API container may be creating the schema at the same moment.
    """
    from app.database import init_db

    for attempt in range(10):
        try:
            await init_db()
            return
        except Exception:
            if attempt == 9:
                raise
            log.warning("Database not ready, retrying in 3s", exc_info=True)
            await asyncio.sleep(3)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await _load_shared_settings()
    log.info("LinkedIn worker ready (%s)", slot_stats())
    task = None
    if engine_enabled():
        task = asyncio.create_task(engine.run_forever())
    yield
    if task:
        engine.stop()
        task.cancel()


app = FastAPI(title="Quickly LinkedIn worker", lifespan=lifespan)


def _require_internal(authorization: str | None) -> None:
    token = (authorization or "").removeprefix("Bearer ").strip()
    try:
        tokens.verify(token, tokens.INTERNAL)
    except ValueError:
        raise HTTPException(status_code=401, detail="unauthorized")


class AccountRef(BaseModel):
    account_id: int


@app.get("/health")
async def health():
    return {
        "ok": True,
        "slots": slot_stats(),
        "engine": engine_enabled(),
        "sessions_running": sorted(engine.running),
        "next_sessions": {str(k): v.isoformat() + "Z" for k, v in engine.next_session.items()},
    }


@app.post("/internal/proxy-check")
async def proxy_check(body: AccountRef, authorization: str | None = Header(default=None)):
    _require_internal(authorization)
    return await check_account_proxy(body.account_id)


@app.post("/internal/delete-profile")
async def delete_profile(body: AccountRef, authorization: str | None = Header(default=None)):
    _require_internal(authorization)
    shutil.rmtree(profile_dir(body.account_id), ignore_errors=True)
    return {"ok": True}


@app.websocket("/api/linkedin/live-login")
async def live_login(ws: WebSocket, token: str = ""):
    try:
        claims = tokens.verify(token, tokens.LIVE_LOGIN)
        account_id = int(claims["sub"])
    except (ValueError, KeyError):
        await ws.close(code=4401)
        return
    await ws.accept()
    await run_live_login(ws, account_id)
