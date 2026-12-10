"""Small helpers shared across modules."""
from __future__ import annotations

import os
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


def _utc_now() -> datetime:
    """Now in UTC; a fixed instant in static mode, so ages in the snapshot baselines ("69d ago") never drift."""
    if os.environ.get("ACAPILOT_STATIC"):
        return datetime(2026, 11, 18, 12, 0, 0, tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def age(ts: str | None) -> str:
    if not ts:
        return "-"
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", ts)
    if not m:
        return "-"
    started = datetime.fromisoformat(m.group(1)).replace(tzinfo=timezone.utc)
    secs = int((_utc_now() - started).total_seconds())
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if secs >= size:
            return f"{secs // size}{unit}"
    return f"{max(secs, 0)}s"


def clip(text: str, width: int = 32) -> str:
    text = str(text)
    return text if len(text) <= width else text[: width - 1] + "…"


def now_ist() -> datetime:
    """Current time in India Standard Time (fixed UTC+05:30, so no tz database is needed on Windows)."""
    if os.environ.get("ACAPILOT_STATIC"):   # snapshot tests: a fixed clock
        return datetime(2026, 1, 15, 12, 0, 0, tzinfo=IST)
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
    if sep and app_name and repo.lower() == app_name.lower():
        return tag
    return short


BADGE_LEN = 4


def deployment_badges(values: list[str]) -> dict[str, str]:
    """Short, readable labels for the BY column: up to four letters of the first name ("Alex", "Sam"), CI for
    pipelines, MI for managed identities. Two different people with the same label get the surname initial
    ("AleL", "AleK"), then two surname letters, then a number. The full value stays in the preview."""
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

    def word(token: str, size: int) -> str:
        return token[:size].capitalize() if token else ""

    def candidates(tokens: list[str]) -> list[str]:
        first, last = tokens[0], tokens[-1] if len(tokens) > 1 else ""
        out = [word(first, BADGE_LEN)]
        if last:
            out += [word(first, BADGE_LEN - 1) + last[0].upper(),
                    word(first, BADGE_LEN - 2) + last[:2].capitalize()]
        return out

    groups: dict[str, list[str]] = {}
    for value, tokens in tokens_by_value.items():
        if not tokens:
            base = "-"
        elif tokens in (["CI"], ["MI"]):
            base = tokens[0]
        else:
            base = candidates(tokens)[0]
        names = groups.setdefault(base, [])
        if value not in names:
            names.append(value)

    badges: dict[str, str] = {}
    taken = {base for base, names in groups.items() if len(names) == 1 or base in ("-", "CI", "MI")}
    for base, names in groups.items():
        if len(names) == 1 or base in ("-", "CI", "MI"):
            badges.update((name, base) for name in names)
            continue
        # Same label, different people: the same person always gets the same label, whatever else is listed.
        same_person: dict[str, str] = {}
        for name in sorted(names):
            person = " ".join(tokens_by_value[name]).lower()
            if person in same_person:
                badges[name] = same_person[person]
                continue
            badge = next((c for c in candidates(tokens_by_value[name])[1:] if c not in taken), "")
            if not badge:
                prefix, suffix = word(tokens_by_value[name][0], BADGE_LEN - 1), 2
                while f"{prefix}{suffix}" in taken:
                    suffix += 1
                badge = f"{prefix}{suffix}"
            taken.add(badge)
            same_person[person] = badges[name] = badge
    return badges


def rev_suffix(revision: str | None, app_name: str) -> str:
    """billing-api--0000123 -> --0000123: the part that differs between an app's revisions."""
    revision = revision or "-"
    prefix = f"{app_name}--"
    return revision[len(app_name):] if app_name and revision.startswith(prefix) else revision
