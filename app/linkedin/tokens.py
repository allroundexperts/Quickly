"""Short-lived JWTs between the API, the LinkedIn worker and the browser.

Signed with Quickly's own secret (``app.auth.SECRET_KEY``), which both the API and
the worker load from the environment or the database at startup.
"""

from __future__ import annotations

from datetime import timedelta

from jose import JWTError, jwt

import app.auth as _auth
from app.time import utcnow

LIVE_LOGIN = "linkedin_live_login"
INTERNAL = "linkedin_internal"


def _sign(claims: dict, minutes: int) -> str:
    return jwt.encode({**claims, "exp": utcnow() + timedelta(minutes=minutes)}, _auth.SECRET_KEY, algorithm=_auth.ALGORITHM)


def live_login_token(account_id: int) -> str:
    """Lets the dashboard's browser open the live-login socket for one account, for 15 minutes."""
    return _sign({"sub": str(account_id), "type": LIVE_LOGIN}, 15)


def internal_token() -> str:
    """Authenticates an API to worker call."""
    return _sign({"type": INTERNAL}, 2)


def verify(token: str, expected_type: str) -> dict:
    """Return the claims, or raise ValueError."""
    try:
        claims = jwt.decode(token, _auth.SECRET_KEY, algorithms=[_auth.ALGORITHM])
    except JWTError as exc:
        raise ValueError("invalid token") from exc
    if claims.get("type") != expected_type:
        raise ValueError("wrong token type")
    return claims
