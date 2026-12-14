"""Lightweight i18n for the /web admin UI (no external dependencies).

Locales are plain JSON dictionaries stored next to this module in ``locales/``.
Spanish (es) is the source catalog and the default locale; English (en) is the
fallback target. Lookups fall back from the requested locale to es and finally
to the key itself, so a missing translation never breaks a page.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

SUPPORTED = ("es", "en")
DEFAULT = "es"
LANG_COOKIE = "sm_lang"
_MADRID = ZoneInfo("Europe/Madrid")

_LOCALES_DIR = Path(__file__).resolve().parent / "locales"


def _load_catalog(code: str) -> dict[str, str]:
    path = _LOCALES_DIR / f"{code}.json"
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return {str(k): str(v) for k, v in data.items()}


# Loaded once at import time: catalogs are small and static.
CATALOGS: dict[str, dict[str, str]] = {code: _load_catalog(code) for code in SUPPORTED}


class _KeepMissing(dict):
    """Leave unknown placeholders untouched instead of raising KeyError."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def normalize_locale(value: str | None) -> str | None:
    """Return a supported locale for ``value`` (e.g. ``en-US`` -> ``en``)."""
    if not value:
        return None
    tag = value.strip().lower().replace("_", "-")
    if tag in SUPPORTED:
        return tag
    base = tag.split("-", 1)[0]
    if base in SUPPORTED:
        return base
    return None


def _from_accept_language(header: str | None) -> str | None:
    if not header:
        return None
    parsed: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")):
        bits = part.strip().split(";")
        tag = bits[0].strip()
        if not tag:
            continue
        q = 1.0
        for param in bits[1:]:
            param = param.strip()
            if param.startswith("q="):
                try:
                    q = float(param[2:])
                except ValueError:
                    q = 0.0
        if q > 0:
            parsed.append((q, -index, tag))
    for _q, _order, tag in sorted(parsed, reverse=True):
        locale = normalize_locale(tag)
        if locale:
            return locale
    return None


def get_locale(request) -> str:
    """Resolve the request locale: cookie -> ?lang= -> Accept-Language -> es."""
    cookie = normalize_locale(request.cookies.get(LANG_COOKIE))
    if cookie:
        return cookie
    query = normalize_locale(request.query_params.get("lang"))
    if query:
        return query
    header = _from_accept_language(request.headers.get("accept-language"))
    if header:
        return header
    return DEFAULT


def translate(locale: str, key: str, **kwargs) -> str:
    """Translate ``key`` for ``locale`` with fallback locale -> es -> key."""
    catalog = CATALOGS.get(locale) or CATALOGS[DEFAULT]
    text = catalog.get(key)
    if text is None:
        text = CATALOGS[DEFAULT].get(key, key)
    if kwargs:
        try:
            return text.format_map(_KeepMissing(kwargs))
        except (ValueError, IndexError):
            return text
    return text


# Short alias used from Python code and templates.
def t(locale: str, key: str, **kwargs) -> str:
    return translate(locale, key, **kwargs)


def _as_datetime(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_MADRID)


def fmt_dt(value, locale: str = DEFAULT) -> str:
    """Format a datetime in Europe/Madrid according to ``locale``.

    Naive datetimes are treated as UTC. es -> 14/12/2026 13:45,
    en -> 12/14/2026 1:45 PM. In templates the locale is bound per request.
    """
    return format_datetime(value, locale)


def format_datetime(value, locale: str = DEFAULT) -> str:
    dt = _as_datetime(value)
    if dt is None:
        return ""
    if locale == "en":
        hour12 = dt.hour % 12 or 12
        ampm = "AM" if dt.hour < 12 else "PM"
        return f"{dt.month}/{dt.day}/{dt.year} {hour12}:{dt.minute:02d} {ampm}"
    return dt.strftime("%d/%m/%Y %H:%M")
