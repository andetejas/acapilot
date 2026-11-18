"""Azure's own diagnostics ("Diagnose and solve problems" detectors) as small green/amber/red verdicts.

Pure parsing, no network. The response shape follows the Microsoft.App ARM "Diagnostics" resource:
properties.metadata {id, name, description, category}, properties.status {statusId, message} and
properties.dataset[] {table {columns, rows}, renderingProperties {type, title}}. Parts of that shape are only
documented as type names, so every key is read case-insensitively and every field is optional.
"""
from __future__ import annotations

from dataclasses import dataclass

CRITICAL, WARNING, INFO, OK, UNKNOWN = "critical", "warning", "info", "ok", "unknown"
ORDER = {CRITICAL: 0, WARNING: 1, INFO: 2, OK: 3, UNKNOWN: 4}

# App Service style statusId: 0=Critical 1=Warning 2=Info 3=Success 4=None
_BY_ID = {0: CRITICAL, 1: WARNING, 2: INFO, 3: OK, 4: UNKNOWN}
_BY_WORD = {"critical": CRITICAL, "error": CRITICAL, "failed": CRITICAL, "warning": WARNING, "warn": WARNING,
            "info": INFO, "information": INFO, "informational": INFO, "success": OK, "ok": OK, "healthy": OK,
            "passed": OK, "none": UNKNOWN, "unknown": UNKNOWN}
INSIGHT_TYPES = {1, 7, "insight", "insights", "status"}   # renderingProperties.type of an insight table


@dataclass
class Detector:
    id: str
    name: str
    category: str = ""
    status: str = UNKNOWN
    summary: str = ""
    details: str = ""


def _get(obj, key: str, default=None):
    """Case-insensitive dict lookup that tolerates anything that is not a dict."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() == key.lower():
                return v
    return default


def _text(value) -> str:
    return " ".join(str(value).split()) if isinstance(value, (str, int, float)) and not isinstance(value, bool) \
        else ""


def status_of(value) -> str:
    """Map a statusId number or a status word to critical/warning/info/ok/unknown."""
    if isinstance(value, bool) or value is None:
        return UNKNOWN
    if isinstance(value, (int, float)):
        return _BY_ID.get(int(value), UNKNOWN)
    word = str(value).strip().lower()
    if word.isdigit():
        return _BY_ID.get(int(word), UNKNOWN)
    return _BY_WORD.get(word, UNKNOWN)


def _insight_rows(dataset) -> list[tuple[str, str]]:
    """(status, message) pairs from the insight tables of a detector's dataset."""
    found = []
    for item in dataset if isinstance(dataset, list) else []:
        rendering = _get(item, "renderingProperties") or {}
        rtype = _get(rendering, "type")
        rtype = rtype.lower() if isinstance(rtype, str) else rtype
        table = _get(item, "table") or {}
        columns = [str(_get(c, "columnName", c) if isinstance(c, dict) else c).lower()
                   for c in _get(table, "columns") or []]
        if "status" not in columns and rtype not in INSIGHT_TYPES:
            continue
        s_at = columns.index("status") if "status" in columns else 0
        m_at = columns.index("message") if "message" in columns else (s_at + 1)
        for row in _get(table, "rows") or []:
            if isinstance(row, list) and len(row) > s_at:
                msg = row[m_at] if len(row) > m_at else ""
                found.append((str(row[s_at]), _text(msg)))
    return found


def parse_detector(doc: dict) -> Detector:
    """One detector document (list item or full read) to a Detector. Never raises on odd input."""
    props = _get(doc, "properties") or {}
    meta = _get(props, "metadata") or {}
    ident = _text(_get(meta, "id")) or _text(_get(doc, "name")) or _text(_get(doc, "id")).rsplit("/", 1)[-1]
    name = _text(_get(meta, "name")) or ident
    status, summary = UNKNOWN, ""
    top = _get(props, "status")
    if isinstance(top, dict):
        status = status_of(_get(top, "statusId"))
        summary = _text(_get(top, "message"))
    rows = _insight_rows(_get(props, "dataset"))
    if rows:
        found = [(status_of(s), m) for s, m in rows]
        worst = min((s for s, _ in found), key=lambda s: ORDER[s])
        if ORDER[worst] < ORDER[status] or status == UNKNOWN:
            status = worst
        if not summary:
            summary = next((m for s, m in found if s == worst and m), "")
        details = "\n".join(m for s, m in found if m and m != summary)
    else:
        details = ""
    if not details:
        details = _text(_get(meta, "description"))
    return Detector(id=ident, name=name, category=_text(_get(meta, "category")), status=status,
                    summary=summary, details=details)


def parse_detector_list(doc) -> list[Detector]:
    """The list response ({"value": [...]}) or a bare list, to Detectors (without insight tables)."""
    items = doc if isinstance(doc, list) else _get(doc, "value") or []
    return [parse_detector(i) for i in items if isinstance(i, dict)]


def sort_detectors(detectors: list[Detector]) -> list[Detector]:
    return sorted(detectors, key=lambda d: (ORDER.get(d.status, 4), d.name.lower()))


def worst(detectors: list[Detector]) -> str:
    """The most severe status present, or "" for an empty list."""
    return min((d.status for d in detectors), key=lambda s: ORDER.get(s, 4), default="")


def counts(detectors: list[Detector]) -> dict[str, int]:
    out: dict[str, int] = {}
    for d in detectors:
        out[d.status] = out.get(d.status, 0) + 1
    return out


def headline(detectors: list[Detector]) -> str:
    """"Azure: 1 critical, 1 warning" (or "Azure: all clear")."""
    c = counts(detectors)
    parts = [f"{c[s]} {s}" for s in (CRITICAL, WARNING) if c.get(s)]
    return "Azure: " + (", ".join(parts) if parts else "all clear" if detectors else "no detectors")


SYMBOL = {CRITICAL: "x", WARNING: "▲", INFO: "●", OK: "●", UNKNOWN: "○"}


def report_lines(detectors: list[Detector]) -> list[str]:
    lines = [f"Azure diagnostics ({headline(detectors)[7:]})"]
    for d in sort_detectors(detectors):
        lines.append(f"[{d.status.upper()}] {d.name}" + (f" - {d.summary}" if d.summary else ""))
    return lines
