"""Small helpers shared across modules."""
from __future__ import annotations

import re
from datetime import datetime, timezone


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
