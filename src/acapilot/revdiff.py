"""What changed between two revisions of one app (pure: no Azure calls, no widgets).

A revision keeps the template it was created from, so two revisions can be compared on image, resources, scale,
environment variables and probes. Secret values are never shown: the comparison reuses compare.snapshot, which masks
anything that looks like a secret and shows a secret reference by name only.

The default pair answers the first incident question: the newest revision against the last healthy one (or, when the
newest is healthy, against the revision before it).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import compare
from .util import _p

AREAS = ("image", "resources", "scale", "env", "probes")


@dataclass(frozen=True)
class Pair:
    older: dict
    newer: dict
    reason: str

    @property
    def names(self) -> tuple[str, str]:
        return self.older.get("name", ""), self.newer.get("name", "")


def created(revision: dict) -> str:
    return str(_p(revision, "createdTime") or "")


def ordered(revisions: list) -> list[dict]:
    """Newest first (by creation time, then name, so the order is the same every time)."""
    return sorted(revisions or [], key=lambda r: (created(r), str(r.get("name", ""))), reverse=True)


def is_healthy(revision: dict) -> bool:
    return str(_p(revision, "healthState") or "").lower() == "healthy"


def pick_pair(revisions: list) -> Pair | None:
    """Newest revision against the last healthy one; None when the app has fewer than two revisions."""
    revs = ordered(revisions)
    if len(revs) < 2:
        return None
    newest, rest = revs[0], revs[1:]
    if is_healthy(newest):
        return Pair(rest[0], newest, "newest revision against the one before it")
    healthy = next((r for r in rest if is_healthy(r)), None)
    if healthy is not None:
        return Pair(healthy, newest, "newest revision (not healthy) against the last healthy one")
    return Pair(rest[0], newest, "newest revision against the one before it (no healthy revision was found)")


def pair_for(revisions: list, name: str) -> Pair | None:
    """The named revision against the revision created just before it; None for the oldest or an unknown name."""
    revs = ordered(revisions)
    for index, revision in enumerate(revs):
        if revision.get("name") == name:
            if index + 1 >= len(revs):
                return None
            return Pair(revs[index + 1], revision, "selected revision against the one created before it")
    return None


def step_older(revisions: list, pair: Pair) -> Pair | None:
    """The same newer revision against the next older one than `pair.older`."""
    revs = ordered(revisions)
    names = [r.get("name") for r in revs]
    if pair.older.get("name") not in names:
        return None
    index = names.index(pair.older.get("name"))
    if index + 1 >= len(revs):
        return None
    return Pair(revs[index + 1], pair.newer, "chosen by hand")


def step_newer(revisions: list, pair: Pair) -> Pair | None:
    """The same newer revision against the next newer one than `pair.older` (never the newer revision itself)."""
    revs = ordered(revisions)
    names = [r.get("name") for r in revs]
    if pair.older.get("name") not in names or pair.newer.get("name") not in names:
        return None
    index = names.index(pair.older.get("name"))
    if index - 1 <= names.index(pair.newer.get("name")):
        return None
    return Pair(revs[index - 1], pair.newer, "chosen by hand")


def snapshot_revision(revision: dict) -> dict[str, dict[str, str]]:
    template = _p(revision, "template") or {}
    snap = compare.snapshot({"properties": {"template": template}})
    return {area: snap.get(area, {}) for area in AREAS}


def diff_revisions(older: dict, newer: dict) -> list[compare.DiffRow]:
    """Rows for every item in either revision: left is the older revision, right the newer one."""
    rows = compare.diff(snapshot_revision(older), snapshot_revision(newer))
    return [row for row in rows if row.area in AREAS]


def swap(rows: list[compare.DiffRow]) -> list[compare.DiffRow]:
    flip = {compare.ONLY_LEFT: compare.ONLY_RIGHT, compare.ONLY_RIGHT: compare.ONLY_LEFT}
    return [compare.DiffRow(r.area, r.item, r.right, r.left, flip.get(r.status, r.status)) for r in rows]


def headline(rows: list[compare.DiffRow]) -> str:
    """'image, env (2), scale' or 'no differences in the template'."""
    counts: dict[str, int] = {}
    for row in rows:
        if row.differs:
            counts[row.area] = counts.get(row.area, 0) + 1
    if not counts:
        return "no differences in the template"
    return ", ".join(area if n == 1 else f"{area} ({n})" for area, n in counts.items())


def report_text(app_name: str, pair: Pair, rows: list[compare.DiffRow]) -> str:
    """Plain text for a ticket or chat: only differences, secrets masked."""
    old, new = pair.names
    lines = [f"acapilot revision diff: {app_name}", f"{old} (created {created(pair.older) or '?'})  ->  "
             f"{new} (created {created(pair.newer) or '?'})", f"Pair: {pair.reason}",
             f"Changed: {headline(rows)}", ""]
    suspects = rank(rows)
    if suspects:
        lines.append("Where to look first (a guide, not a verdict):")
        for n, suspect in enumerate(suspects[:5], 1):
            lines.append(f"  {n}. {suspect.row.item} [{suspect.level} {suspect.score}]: {'; '.join(suspect.reasons)}")
        lines.append("")
    area = ""
    for row in rows:
        if not row.differs:
            continue
        if row.area != area:
            area = row.area
            lines.append(f"[{compare.AREA_TITLES[area]}]")
        lines.append(f"  {row.item}")
        lines.append(f"    {old}: {row.left or '(missing)'}")
        lines.append(f"    {new}: {row.right or '(missing)'}")
    if not any(r.differs for r in rows):
        lines.append("The two revisions have the same image, resources, scale, environment and probes.")
        lines.append("A restart, a traffic change or a change outside the template would not show here.")
    return "\n".join(lines).rstrip() + "\n"


# ---- suspect ranking -------------------------------------------------------------------------------------------
# Every point has a visible reason. The score is a guide for where to look first, not a verdict.
_BASE = {"image": 50, "env": 30, "probes": 30, "resources": 25, "scale": 15}
_POINTS_AT_SERVICE = ("url", "uri", "host", "endpoint", "connection", "server", "address", "dsn", "broker")
_UNITS = {"ki": 1 / 1024, "mi": 1, "gi": 1024, "k": 1 / 1000, "m": 1, "g": 1000}


@dataclass(frozen=True)
class Suspect:
    row: compare.DiffRow
    score: int
    reasons: tuple[str, ...]

    @property
    def level(self) -> str:
        return "high" if self.score >= 60 else "medium" if self.score >= 35 else "low"


def _number(text: str) -> float | None:
    """'0.5' -> 0.5, '1Gi' -> 1024 (MiB), '500m' -> 500; None when it is not a plain quantity."""
    match = re.fullmatch(r"\s*([0-9]*\.?[0-9]+)\s*([A-Za-z]*)\s*", text or "")
    if not match:
        return None
    unit = match.group(2).lower()
    if unit and unit not in _UNITS:
        return None
    return float(match.group(1)) * _UNITS.get(unit, 1)


def _image_parts(ref: str) -> tuple[str, str]:
    """'acr.io/app:1.2' -> ('acr.io/app', '1.2'); a digest is ignored; no tag gives ''."""
    ref = (ref or "").partition("@")[0]
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        base, _, tag = ref.rpartition(":")
        return base, tag
    return ref, ""


def _score_row(row: compare.DiffRow) -> tuple[int, list[str]]:
    score, reasons = _BASE.get(row.area, 10), []
    old, new = row.left, row.right
    if row.area == "image":
        reasons.append("the container image changed: new code is the most common cause")
        (old_base, _), (new_base, new_tag) = _image_parts(old), _image_parts(new)
        if old_base and new_base and old_base != new_base:
            score += 10
            reasons.append("it comes from a different repository")
        if new_tag in ("", "latest"):
            score += 10
            reasons.append("the new image has no fixed tag, so what runs can change without a new revision")
    elif row.area == "env":
        if row.status == compare.ONLY_LEFT:
            score += 15
            reasons.append("a variable the older revision had is gone")
        elif row.status == compare.ONLY_RIGHT:
            score += 5
            reasons.append("a new variable was added")
        else:
            reasons.append("an environment variable has a new value")
        if old.startswith("secret:") or new.startswith("secret:"):
            score += 10
            reasons.append("a secret reference is involved (a missing or wrong secret fails at start)")
        if any(word in row.item.lower() for word in _POINTS_AT_SERVICE):
            score += 10
            reasons.append("it looks like the address of another service")
    elif row.area == "probes":
        if row.status == compare.ONLY_LEFT:
            score += 5
            reasons.append("a health probe was removed")
        elif row.status == compare.ONLY_RIGHT:
            score += 10
            reasons.append("a new health probe was added: a wrong path or port makes a healthy app look broken")
        else:
            score += 10
            reasons.append("a health probe changed: a wrong path, port or timing restarts a working app")
    elif row.area == "resources":
        a, b = _number(old), _number(new)
        if a is not None and b is not None and b < a:
            score += 25
            reasons.append(f"{row.item} went down: running out of {row.item} kills or slows the app")
        elif a is not None and b is not None:
            score -= 5
            reasons.append(f"{row.item} went up: unlikely to hurt, but it can fail to schedule")
        else:
            reasons.append(f"{row.item} changed")
    elif row.area == "scale":
        a, b = _number(old), _number(new)
        if row.item.startswith("max") and a is not None and b is not None and b < a:
            score += 15
            reasons.append("fewer replicas allowed at peak")
        elif row.item.startswith("min") and b == 0:
            score += 20
            reasons.append("the app can now scale to zero: the first request waits for a cold start")
        else:
            reasons.append("the replica range changed")
    return max(0, min(score, 100)), reasons


def rank(rows: list[compare.DiffRow]) -> list[Suspect]:
    """Only the differing rows, most suspicious first (ties keep the order they are shown in)."""
    changed = [r for r in rows if r.differs]
    out = []
    for row in changed:
        score, reasons = _score_row(row)
        if len(changed) == 1:
            reasons.append("it is the only difference between the two revisions")
            score = min(100, score + 10)
        out.append(Suspect(row, score, tuple(reasons)))
    return sorted(out, key=lambda s: -s.score)
