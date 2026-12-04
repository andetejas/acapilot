"""What changed between two revisions of one app (pure: no Azure calls, no widgets).

A revision keeps the template it was created from, so two revisions can be compared on image, resources, scale,
environment variables and probes. Secret values are never shown: the comparison reuses compare.snapshot, which masks
anything that looks like a secret and shows a secret reference by name only.

The default pair answers the first incident question: the newest revision against the last healthy one (or, when the
newest is healthy, against the revision before it).
"""
from __future__ import annotations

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
