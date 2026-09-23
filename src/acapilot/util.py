"""Small helpers shared across modules."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def _p(obj: dict, key: str, default=None):
    return (obj.get("properties") or {}).get(key, default)


def short_image(image: str | None) -> str:
    """acrname.azurecr.io/team/ms-billing:1.0.3 -> ms-billing:1.0.3"""
    return (image or "-").rsplit("/", 1)[-1]


def is_prod(env: str) -> bool:
    return bool(re.search(r"(^|[-_])(prd|prod|production)($|[-_])", env or "", re.I))


def age(ts: str | None) -> str:
    if not ts:
        return "-"
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", ts)
    if not m:
        return "-"
    started = datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc)
    secs = int((datetime.now(timezone.utc) - started).total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if secs >= size:
            return f"{secs // size}{unit}"
    return f"{max(secs, 0)}s"


def clip(text: str, width: int = 32) -> str:
    text = str(text)
    return text if len(text) <= width else text[: width - 1] + "…"


def now_ist() -> datetime:
    """Current time in India Standard Time (fixed UTC+05:30, so no tz database is needed on Windows)."""
    return datetime.now(IST)


def deployed_text(ts: str | None) -> str:
    """Azure UTC timestamp -> '1d ago · 22 Sep 11:14' (time in IST), or '-' when unknown."""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", ts or "")
    if not m:
        return "-"
    moment = datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc).astimezone(IST)
    return f"{age(ts) + ' ago':>7} · {moment:%d %b %H:%M}"


def image_tag(image: str | None, app_name: str = "") -> str:
    """acr.io/team/ms-billing-service:1.0.3 -> 1.0.3 when the repository is named like the app, else repo:tag."""
    short = short_image(image)
    repo, sep, tag = short.rpartition(":")
    if sep and app_name and repo == app_name:
        return tag
    return short


def rev_suffix(revision: str | None, app_name: str) -> str:
    """ms-billing-service--0000123 -> --0000123: the part that differs between an app's revisions."""
    revision = revision or "-"
    prefix = f"{app_name}--"
    return revision[len(app_name):] if app_name and revision.startswith(prefix) else revision
