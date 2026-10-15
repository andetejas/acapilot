"""Small helpers shared across modules."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def prop(obj: dict, key: str, default=None):
    """A field from an Azure resource's "properties" block: prop(revision, "active") reads
    revision["properties"]["active"]. Missing properties give the default instead of an error."""
    return (obj.get("properties") or {}).get(key, default)


_p = prop  # short name used throughout the code; prop() is the readable one for new code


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
    """acr.io/team/billing-api:1.0.3 -> 1.0.3 when the repository is named like the app, else repo:tag."""
    short = short_image(image)
    repo, sep, tag = short.rpartition(":")
    if sep and app_name and repo == app_name:
        return tag
    return short


def deployment_badges(values: list[str]) -> dict[str, str]:
    """Create short, collision-aware list labels without exposing full identities in the table."""
    tokens_by_value: dict[str, list[str]] = {}
    for value in values:
        text = (value or "").strip()
        lower = text.lower()
        if not text:
            tokens_by_value[value] = []
        elif any(term in lower for term in ("managed identity", "managedidentity", "system-assigned")):
            tokens_by_value[value] = ["MI"]
        elif any(term in lower for term in ("github actions", "azure pipelines", "pipeline", "build service")):
            tokens_by_value[value] = ["CI"]
        else:
            username = text.split("@", 1)[0]
            tokens = re.findall(r"[A-Za-z0-9]+", username)
            if tokens and tokens[0].lower() == "z" and len(tokens) > 1:
                tokens.pop(0)
            tokens_by_value[value] = tokens

    bases: dict[str, list[str]] = {}
    for value, tokens in tokens_by_value.items():
        if not tokens:
            base = "-"
        elif len(tokens) == 1:
            base = tokens[0][:2].upper()
        else:
            base = "".join(token[0] for token in (tokens[0], tokens[-1])).upper()
        names = bases.setdefault(base, [])
        if value not in names:
            names.append(value)

    badges: dict[str, str] = {}
    for base, names in bases.items():
        if len(names) == 1 or base in ("-", "CI", "MI"):
            badges.update((name, base) for name in names)
            continue
        used: set[str] = set()
        for name in sorted(names):
            tokens = tokens_by_value[name]
            surname = tokens[-1] if len(tokens) > 1 else (tokens[0] if tokens else "")
            badge = base
            for index in range(1, len(surname)):
                candidate = base + surname[index].upper()
                if candidate not in used:
                    badge = candidate
                    break
            else:
                suffix = 2
                while f"{base}{suffix}" in used:
                    suffix += 1
                badge = f"{base}{suffix}"
            used.add(badge)
            badges[name] = badge
    return badges


def rev_suffix(revision: str | None, app_name: str) -> str:
    """billing-api--0000123 -> --0000123: the part that differs between an app's revisions."""
    revision = revision or "-"
    prefix = f"{app_name}--"
    return revision[len(app_name):] if app_name and revision.startswith(prefix) else revision
