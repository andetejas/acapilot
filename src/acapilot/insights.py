"""Azure Monitor metrics and the activity log for one app, turned into small text charts and a change list.

Pure: no Azure calls. azure.py fetches the JSON (one metrics call per app and time range, one activity-log call per
app), this module parses it. Fetches happen only for the app you select, so they do not add to the fleet-wide
refresh that the throttling work keeps small.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import glyphs
from .evidence import parse_time
from .util import IST

# (key, Azure metric name, aggregation to read, label, kind) - see "Supported metrics for Microsoft.App/containerapps"
METRICS = (
    ("cpu", "UsageNanoCores", "average", "CPU", "cores"),
    ("memory", "WorkingSetBytes", "average", "Memory", "bytes"),
    ("requests", "Requests", "total", "Requests", "count"),
    ("latency", "ResponseTime", "average", "Latency", "ms"),
    ("replicas", "Replicas", "maximum", "Replicas", "count"),
    ("restarts", "RestartCount", "maximum", "Restarts", "count"),
)
METRIC_NAMES = ",".join(m[1] for m in METRICS)
WINDOWS = {"1h": ("PT1H", "PT1M"), "6h": ("PT6H", "PT5M"), "24h": ("P1D", "PT15M")}
BARS = glyphs.SPARK_UNICODE   # safe mode (Windows console fonts) uses glyphs.SPARK_SAFE


@dataclass
class Series:
    key: str
    label: str
    kind: str
    points: list[tuple[datetime, float | None]] = field(default_factory=list)

    @property
    def values(self) -> list[float]:
        return [v for _, v in self.points if v is not None]

    @property
    def last(self) -> float | None:
        values = self.values
        return values[-1] if values else None

    @property
    def peak(self) -> float | None:
        values = self.values
        return max(values) if values else None

    @property
    def mean(self) -> float | None:
        values = self.values
        return sum(values) / len(values) if values else None

    @property
    def total(self) -> float | None:
        values = self.values
        return sum(values) if values else None


def parse_metrics(document: dict) -> dict[str, Series]:
    """Azure Monitor metrics response -> {key: Series}. Unknown or empty metrics are simply missing."""
    wanted = {name.lower(): (key, aggregation, label, kind) for key, name, aggregation, label, kind in METRICS}
    out: dict[str, Series] = {}
    for metric in (document or {}).get("value") or []:
        name = str((metric.get("name") or {}).get("value") or "").lower()
        if name not in wanted:
            continue
        key, aggregation, label, kind = wanted[name]
        series = Series(key, label, kind)
        # Without a dimension filter Azure returns one combined time series; add up any extras defensively.
        merged: dict[datetime, float | None] = {}
        for ts in metric.get("timeseries") or []:
            for point in ts.get("data") or []:
                moment = parse_time(str(point.get("timeStamp") or ""))
                if moment is None:
                    continue
                value = point.get(aggregation)
                if value is None:
                    merged.setdefault(moment, None)
                else:
                    merged[moment] = (merged.get(moment) or 0.0) + float(value)
        series.points = sorted(merged.items())
        out[key] = series
    return out


def sparkline(values: list[float | None], width: int = 30, bars: str | None = None) -> str:
    """Values -> '▁▂▅█' text chart, resampled to `width` cells; gaps (no data) are spaces.

    `bars` defaults to what the terminal can draw: eighth blocks, or ░▒▓█ in safe mode (see glyphs.py)."""
    bars = bars or glyphs.spark_bars()
    if not values or width <= 0:
        return ""
    if len(values) > width:   # keep the peak of each bucket, so short spikes stay visible
        size = len(values) / width
        buckets = []
        for i in range(width):
            chunk = [v for v in values[int(i * size):max(int((i + 1) * size), int(i * size) + 1)] if v is not None]
            buckets.append(max(chunk) if chunk else None)
        values = buckets
    present = [v for v in values if v is not None]
    if not present:
        return " " * len(values)
    low, high = min(present), max(present)
    span = high - low
    out = []
    for v in values:
        if v is None:
            out.append(" ")
        elif span == 0:
            out.append(bars[0] if high == 0 else bars[(len(bars) - 1) // 2])
        else:
            out.append(bars[min(len(bars) - 1, int((v - low) / span * (len(bars) - 1) + 0.5))])
    return "".join(out)


def human(value: float | None, kind: str) -> str:
    if value is None:
        return "–"
    if kind == "cores":
        cores = value / 1e9
        return f"{cores:.2f} cores" if cores >= 0.01 else f"{value / 1e6:.0f} mcores"
    if kind == "bytes":
        for unit, size in (("GiB", 1024 ** 3), ("MiB", 1024 ** 2), ("KiB", 1024)):
            if value >= size:
                return f"{value / size:.1f} {unit}" if unit == "GiB" else f"{value / size:.0f} {unit}"
        return f"{value:.0f} B"
    if kind == "ms":
        return f"{value:.0f} ms" if value < 1000 else f"{value / 1000:.1f} s"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}M"
    if value >= 1000:
        return f"{value / 1000:.1f}k"
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.1f}"


def headline(series: Series) -> str:
    """The number worth showing next to a chart: total requests, otherwise the latest value."""
    if series.key == "requests":
        return human(series.total, series.kind) + " total"
    return human(series.last, series.kind)


def summary_line(metrics: dict[str, Series], width: int = 8) -> list[tuple[str, str, str]]:
    """[(label, chart, value)] for the compact preview line; restarts only when there were any."""
    out = []
    for key in ("cpu", "memory", "requests", "latency", "restarts"):
        if key in metrics and metrics[key].values:
            s = metrics[key]
            if key == "restarts" and not s.peak:
                continue
            out.append((s.label, sparkline([v for _, v in s.points], width), headline(s)))
    return out


# ---- activity log ---------------------------------------------------------------------------------------------
_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
OPERATIONS = {
    "microsoft.app/containerapps/write": "updated",
    "microsoft.app/containerapps/delete": "deleted",
    "microsoft.app/containerapps/revisions/restart/action": "restarted a revision",
    "microsoft.app/containerapps/revisions/activate/action": "activated a revision",
    "microsoft.app/containerapps/revisions/deactivate/action": "deactivated a revision",
    "microsoft.app/containerapps/start/action": "started",
    "microsoft.app/containerapps/stop/action": "stopped",
}
FINAL = {"succeeded", "failed", "canceled"}


@dataclass
class Change:
    when: datetime
    who: str          # display value: e-mail, "pipeline (service principal …)", "managed identity …"
    kind: str         # user, pipeline, identity, unknown
    what: str
    status: str

    def when_text(self) -> str:
        return self.when.astimezone(IST).strftime("%d %b %H:%M IST")


_SHORT_ID = re.compile(r"^[0-9a-f]{8}$", re.I)


def pipeline_name(names: dict | None, ident: str) -> str:
    """The configured name for a pipeline id: a full GUID (any case) or its first 8 characters. '' if unmapped."""
    ident = (ident or "").strip().lower()
    if not names or not (_GUID.match(ident) or _SHORT_ID.match(ident)):
        return ""
    for key, value in names.items():
        key, text = str(key).strip().lower(), str(value or "").strip()
        if text and key and (key == ident or (len(key) == 8 and key == ident[:8])):
            return text
    return ""


def pipeline_label(names: dict | None, ident: str) -> str:
    """'ADO billing release (pipeline 4b427351)' for a mapped id, otherwise ''."""
    name = pipeline_name(names, ident)
    return f"{name} (pipeline {ident.strip()[:8].lower()})" if name else ""


def translate_deployer(value: str, names: dict | None) -> str:
    """A deployedBy value that is itself a mapped GUID / 8-character id becomes its pipeline name; else unchanged."""
    return pipeline_label(names, value) or value


def who_is(caller: str, claims: dict | None, names: dict | None = None) -> tuple[str, str]:
    """(display value, kind) for an activity-log caller. Pipelines sign in as service principals (a GUID).
    `names` is the optional [pipelines] map from config.toml."""
    caller = (caller or "").strip()
    claims = claims or {}
    if claims.get("xms_mirid") or "managedidentit" in str(claims.get("xms_az_rid", "")).lower():
        return f"managed identity {str(claims.get('xms_mirid', '')).rsplit('/', 1)[-1] or caller[:8]}", "identity"
    if "@" in caller:
        return caller, "user"
    if _GUID.match(caller) or claims.get("idtyp") == "app" or claims.get("appidacr") in ("1", "2"):
        return pipeline_label(names, caller) or f"pipeline (service principal {caller[:8]})", "pipeline"
    return (caller, "user") if caller else ("unknown", "unknown")


def parse_activity(events: list[dict], names: dict | None = None) -> list[Change]:
    """Activity-log events -> one Change per operation (its final status), newest first."""
    by_operation: dict[str, Change] = {}
    for event in events or []:
        operation = str((event.get("operationName") or {}).get("value") or "").lower()
        what = OPERATIONS.get(operation)
        status = str((event.get("status") or {}).get("value") or "").lower()
        when = parse_time(str(event.get("eventTimestamp") or ""))
        if not what or status not in FINAL or when is None:
            continue
        who, kind = who_is(str(event.get("caller") or ""), event.get("claims"), names)
        key = str(event.get("correlationId") or event.get("operationId") or f"{operation}{when.isoformat()}")
        change = Change(when, who, kind, what, status)
        if key not in by_operation or when > by_operation[key].when:
            by_operation[key] = change
    return sorted(by_operation.values(), key=lambda c: c.when, reverse=True)


def last_deployer(changes: list[Change]) -> str:
    """Who made the newest successful update: used for the BY column when the app has no deployedBy tag."""
    for change in changes:
        if change.what == "updated" and change.status == "succeeded":
            return change.who
    return ""


def activity_filter(app_id: str, days: int = 89, now: datetime | None = None) -> str:
    """$filter for the activity log of one app (the log keeps 90 days)."""
    from datetime import timedelta
    now = now or datetime.now(timezone.utc)
    start = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"eventTimestamp ge '{start}' and resourceUri eq '{app_id}'"
