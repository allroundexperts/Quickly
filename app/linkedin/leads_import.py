"""Parse uploaded CSVs of LinkedIn profiles."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urlsplit

_ALIASES: dict[str, tuple[str, ...]] = {
    "profile_url": (
        "profile url", "profileurl", "linkedin url", "linkedin", "linkedin profile",
        "linkedin profile url", "person linkedin url", "url", "profile",
    ),
    "first_name": ("first name", "firstname", "first", "given name"),
    "last_name": ("last name", "lastname", "last", "surname", "family name"),
    "company": ("company", "company name", "organization", "organisation", "account name"),
    "title": ("title", "job title", "position", "headline", "role"),
}

_HOST_RE = re.compile(r"(^|\.)linkedin\.com$", re.I)
_PATH_RE = re.compile(r"^/in/([^/]+)", re.I)


def _norm_header(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_\-]+", " ", h.strip().lower()))


def normalize_profile_url(raw: str | None) -> str | None:
    """Return ``https://www.linkedin.com/in/<slug>`` for any personal profile URL form, else None.

    Accepts URLs with or without a scheme, country subdomains, query strings,
    trailing slashes and sub-pages such as ``/details/experience``.
    """
    value = (raw or "").strip()
    if not value:
        return None
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if not parts.hostname or not _HOST_RE.search(parts.hostname):
        return None
    m = _PATH_RE.match(parts.path)
    if not m:
        return None
    slug = unquote(m.group(1)).strip().lower()
    if not slug:
        return None
    return "https://www.linkedin.com/in/" + quote(slug, safe="-_.~")


@dataclass
class ParsedLead:
    profile_url: str
    first_name: str | None = None
    last_name: str | None = None
    company: str | None = None
    title: str | None = None
    custom_data: dict[str, str] = field(default_factory=dict)


@dataclass
class ParseResult:
    leads: list[ParsedLead] = field(default_factory=list)
    invalid_rows: int = 0
    duplicate_rows: int = 0
    url_column: str | None = None
    mapped: dict[str, str] = field(default_factory=dict)


def parse_leads_csv(text: str) -> ParseResult:
    text = text.lstrip("﻿")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    headers = [h.strip() for h in (reader.fieldnames or []) if h]
    rows = [
        {(k or "").strip(): (v or "").strip() if isinstance(v, str) else "" for k, v in row.items()}
        for row in reader
        if any((v or "").strip() for v in row.values() if isinstance(v, str))
    ]

    mapped: dict[str, str] = {}
    for fld, aliases in _ALIASES.items():
        for h in headers:
            if _norm_header(h) in aliases:
                mapped[fld] = h
                break
    if "profile_url" not in mapped:
        # Fall back to any column whose values look like LinkedIn profile URLs.
        for h in headers:
            if any(normalize_profile_url(r.get(h)) for r in rows[:20]):
                mapped["profile_url"] = h
                break

    result = ParseResult(url_column=mapped.get("profile_url"), mapped=mapped)
    if not result.url_column:
        result.invalid_rows = len(rows)
        return result

    used = set(mapped.values())
    seen: set[str] = set()
    for row in rows:
        url = normalize_profile_url(row.get(result.url_column))
        if not url:
            result.invalid_rows += 1
            continue
        if url in seen:
            result.duplicate_rows += 1
            continue
        seen.add(url)

        def pick(name: str) -> str | None:
            col = mapped.get(name)
            return (row.get(col) or None) if col else None

        result.leads.append(
            ParsedLead(
                profile_url=url,
                first_name=pick("first_name"),
                last_name=pick("last_name"),
                company=pick("company"),
                title=pick("title"),
                custom_data={h: row[h] for h in headers if h not in used and row.get(h)},
            )
        )
    return result
