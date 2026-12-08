"""Hand-off: one read-only snapshot of an app for a colleague, a ticket or a postmortem.

`collect` reads what acapilot already knows how to read (app, revisions, activity log, metrics, system log,
diagnosis) and records what it could not read instead of failing. `bundle_text` turns that into an evidence bundle;
`postmortem_text` turns the same facts into a postmortem draft with blanks for the parts only a person can write.
Both are plain markdown. Secret values never appear: log lines go through masking.redact and the revision
comparison masks secrets.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import __version__, diagnose, insights, revdiff
from . import evidence as ev
from .masking import redact
from .models import AppInfo
from .util import _p

LOG_LINES = 15
ACTIVITY_ROWS = 8
REVISION_ROWS = 5


@dataclass
class Snapshot:
    app: AppInfo
    taken: datetime
    app_json: dict = field(default_factory=dict)
    revisions: list = field(default_factory=list)
    changes: list = field(default_factory=list)
    metrics: list = field(default_factory=list)       # [(label, value)]
    system_lines: list = field(default_factory=list)
    findings: list = field(default_factory=list)
    gaps: list = field(default_factory=list)           # things that could not be read, with the reason

    @property
    def pair(self) -> revdiff.Pair | None:
        return revdiff.pick_pair(self.revisions)

    @property
    def rows(self) -> list:
        pair = self.pair
        return revdiff.diff_revisions(pair.older, pair.newer) if pair else []


def collect(az, app: AppInfo, names: dict | None = None, now: datetime | None = None) -> Snapshot:
    """Read everything for one app. Each read is separate: one that fails becomes a gap, not an error."""
    snap = Snapshot(app, now or datetime.now(timezone.utc))

    def read(label: str, call, default):
        try:
            return call()
        except Exception as exc:
            snap.gaps.append(f"{label}: {redact(str(exc))[:160]}")
            return default

    snap.app_json = read("app", lambda: az.app(app.id), {}) or {}
    snap.revisions = read("revisions", lambda: az.revisions(app.id), []) or []
    if snap.revisions:
        app.apply_revisions(snap.revisions)
    events = read("activity log", lambda: az.activity(app.id), []) or []
    snap.changes = insights.parse_activity(events, names)
    document = read("metrics", lambda: az.metrics(app.id, "1h"), {}) or {}
    snap.metrics = [(label, value) for label, _chart, value in insights.summary_line(insights.parse_metrics(document))]
    snap.system_lines = read("system log", lambda: az.recent_logs(app, "system", tail=100, max_lines=200), []) or []
    snap.findings = read("diagnosis", lambda: diagnose.analyze(app, snap.app_json, snap.revisions, {},
                                                                system_lines=snap.system_lines), []) or []
    return snap


# ---- text ---------------------------------------------------------------------------------------------------
def _utc(value) -> str:
    when = value if isinstance(value, datetime) else ev.parse_time(str(value or ""))
    return when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if when else "?"


def _cell(text) -> str:
    return redact(str(text if text not in (None, "") else "-")).replace("|", "/").replace("\n", " ")


def _status_lines(snap: Snapshot) -> list[str]:
    a = snap.app
    return [f"- App: {a.name} ({a.env}{', ' + a.env_type if a.env_type else ''}), resource group {a.rg}, {a.location}",
            f"- Provisioning: {a.prov or '-'} · running: {a.running or '-'} · replicas: "
            f"{'-' if a.replicas is None else a.replicas}",
            f"- Latest revision: {a.latest or '-'} · latest ready: {a.ready or '-'}",
            f"- Address: {a.fqdn or '(no ingress)'}"]


def _revision_table(snap: Snapshot) -> list[str]:
    revs = revdiff.ordered(snap.revisions)[:REVISION_ROWS]
    if not revs:
        return ["No revisions could be read."]
    lines = ["| Revision | Created | Health | Active | Replicas |", "| --- | --- | --- | --- | --- |"]
    for r in revs:
        lines.append(f"| {_cell(r.get('name'))} | {_utc(revdiff.created(r))} | {_cell(_p(r, 'healthState'))} | "
                     f"{_cell(_p(r, 'active'))} | {_cell(_p(r, 'replicas'))} |")
    return lines


def _changed_lines(snap: Snapshot) -> list[str]:
    pair = snap.pair
    if pair is None:
        return ["Fewer than two revisions, so there is nothing to compare."]
    old, new = pair.names
    suspects = revdiff.rank(snap.rows)
    lines = [f"{old} -> {new} ({pair.reason}). Changed: {revdiff.headline(snap.rows)}."]
    for n, s in enumerate(suspects[:5], 1):
        lines.append(f"{n}. **{s.row.item}** [{s.level} {s.score}]: {'; '.join(s.reasons)}")
        lines.append(f"   - {old}: {_cell(s.row.left or '(missing)')}")
        lines.append(f"   - {new}: {_cell(s.row.right or '(missing)')}")
    if suspects:
        lines.append("")
        lines.append("The ranking is a guide for where to look first, not a verdict.")
    return lines


def _activity_lines(snap: Snapshot) -> list[str]:
    if not snap.changes:
        return ["No changes were found in the activity log (it keeps 90 days)."]
    return [f"- {c.when.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}: {_cell(c.who)} {c.what} "
            f"({c.status})" for c in snap.changes[:ACTIVITY_ROWS]]


def _finding_lines(snap: Snapshot) -> list[str]:
    lines = []
    for f in snap.findings[:6]:
        confidence = f" (confidence: {f.confidence})" if f.confidence else ""
        lines.append(f"- **{f.severity}** {_cell(f.title)}{confidence}")
        if f.detail:
            lines.append(f"  - {_cell(f.detail)[:300]}")
        for line in f.evidence[:3]:
            lines.append(f"  - `{_cell(line)[:200]}`")
    return lines or ["No findings."]


def _limits(snap: Snapshot) -> list[str]:
    lines = ["- Read-only snapshot: nothing was changed. Secret values are masked.",
             "- The revision comparison covers the template only. Traffic splits, restarts and changes outside the "
             "template do not show in it.",
             "- Log lines are the most recent few hundred, not the whole history."]
    lines += [f"- Could not read {gap}" for gap in snap.gaps]
    return lines


def bundle_text(snap: Snapshot) -> str:
    a = snap.app
    out = [f"# Evidence: {a.name}", "", f"Taken {_utc(snap.taken)} with acapilot {__version__}.", "",
           "## State now", *_status_lines(snap), "", "## Revisions", *_revision_table(snap), "",
           "## What changed", *_changed_lines(snap), "", "## Recent changes (activity log)", *_activity_lines(snap), ""]
    if snap.metrics:
        out += ["## Last hour", *[f"- {label}: {value}" for label, value in snap.metrics], ""]
    out += ["## Findings", *_finding_lines(snap), ""]
    if snap.system_lines:
        tail = [redact(line.rstrip())[:240] for line in snap.system_lines[-LOG_LINES:]]
        out += ["## Recent system log", "```", *tail, "```", ""]
    out += ["## Limits of this snapshot", *_limits(snap)]
    return "\n".join(out).rstrip() + "\n"


def _timeline(snap: Snapshot) -> list[tuple[datetime, str]]:
    items: list[tuple[datetime, str]] = []
    for r in snap.revisions:
        when = ev.parse_time(revdiff.created(r))
        if when:
            items.append((when, f"Revision {r.get('name')} created ({_cell(_p(r, 'healthState'))})"))
    for c in snap.changes:
        items.append((c.when.astimezone(timezone.utc), f"{_cell(c.who)} {c.what} ({c.status})"))
    return sorted(items, key=lambda item: item[0])[-12:]


def postmortem_text(snap: Snapshot) -> str:
    a = snap.app
    top = revdiff.rank(snap.rows)[:3]
    out = [f"# Postmortem (draft): {a.name}", "",
           "> Draft written from acapilot's read-only snapshot. Lines marked TODO need a person. Nothing here is a "
           "confirmed cause.", "",
           f"- App: {a.name} ({a.env}) · snapshot {_utc(snap.taken)} · acapilot {__version__}",
           "- Author: TODO", "- Status: draft", "",
           "## Summary", "TODO: two sentences. What broke, for whom, and how it was fixed.", "",
           "## Impact", "TODO: who was affected, from when to when, and how you know.", "",
           "## Timeline (from revisions and the activity log, times in UTC)"]
    out += [f"- {when.strftime('%Y-%m-%d %H:%M')}: {text}" for when, text in _timeline(snap)] or ["- Nothing found."]
    out += ["- TODO: add detection, escalation and the fix with times", "",
            "## Candidate causes (not confirmed)"]
    out += [f"{n}. {s.row.item}: {'; '.join(s.reasons)}" for n, s in enumerate(top, 1)] or \
        ["No template differences between the compared revisions."]
    out += ["", "TODO: say which candidate was the cause, and how it was confirmed.", "",
            "## Evidence", *_finding_lines(snap), "",
            "## What went well", "TODO", "", "## What went badly", "TODO", "",
            "## Follow-up actions", "TODO: one owner and one date for each.", "",
            "## Limits of this draft", *_limits(snap)]
    return "\n".join(out).rstrip() + "\n"
