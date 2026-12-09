"""A fixed browser identity per account, matched to its proxy's country."""

from __future__ import annotations

import secrets

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
]

VIEWPORTS = [
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1280, "height": 800},
]

COUNTRY_LOCALE = {
    "US": "en-US", "GB": "en-GB", "CA": "en-CA", "AU": "en-AU", "IN": "en-IN", "PK": "en-PK",
    "IE": "en-IE", "DE": "de-DE", "FR": "fr-FR", "ES": "es-ES", "IT": "it-IT", "NL": "nl-NL",
    "AE": "en-AE", "SG": "en-SG", "SA": "en-SA",
}


def create_fingerprint(country: str | None, timezone: str | None) -> dict:
    return {
        "user_agent": secrets.choice(USER_AGENTS),
        "viewport": dict(secrets.choice(VIEWPORTS)),
        "locale": COUNTRY_LOCALE.get((country or "").upper(), "en-US"),
        "timezone_id": timezone or "UTC",
    }
