"""Log Analytics as a log source: building KQL and reading answers. No network here (azure.py does the calls).

Container Apps send console output and system events to a Log Analytics workspace. That path uses only HTTPS to
api.loganalytics.io, so it keeps working where the log-stream endpoint of the app is blocked by a company proxy.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

LABEL = "Log Analytics, ~2-5 min delay"
SCOPE = "https://api.loganalytics.io/.default"
QUERY_URL = "https://api.loganalytics.io/v1/workspaces/{workspace}/query"
DIAGNOSTIC_API = "2021-05-01-preview"
WORKSPACE_API = "2022-10-01"

# The two shapes of the same tables. "cl" is the classic custom-log form (columns end in _s), "std" is the
# resource-specific / diagnostic-settings form.
FORMS = ("cl", "std")
TABLES = {("console", "cl"): "ContainerAppConsoleLogs_CL", ("console", "std"): "ContainerAppConsoleLogs",
          ("system", "cl"): "ContainerAppSystemLogs_CL", ("system", "std"): "ContainerAppSystemLogs"}

NO_WORKSPACE = ("This environment does not send logs to a Log Analytics workspace, so there is nothing to read "
                "there. Turn on logging for the Container Apps environment, or use the az CLI.")
NO_ACCESS = ("You cannot read this Log Analytics workspace. Ask for the 'Log Analytics Reader' role on it "
             "(or on the resource group).")
NO_TABLE = ("The Log Analytics workspace has no Container Apps log table yet (ContainerAppConsoleLogs_CL / "
            "ContainerAppConsoleLogs). Tables appear a few minutes after the first log line, or this environment "
            "sends its logs to another workspace.")
NO_ROWS = "Log Analytics: no log rows in the last hour (logs arrive 2-5 minutes after they are written)"


def kql_string(value: str) -> str:
    """A KQL string literal; quotes and backslashes in the value cannot end the string early."""
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def column(name: str, form: str) -> str:
    return name + "_s" if form == "cl" else name


# The columns each query returns, as (output name, column name). Explicit, so the classic form's `Type_s` (the event
# level, Normal / Warning) never meets the built-in `Type` column (the table name) once `_s` is dropped. Missing
# columns come back empty (column_ifexists) instead of failing the whole query.
COLUMNS = {
    "console": (("Log", "Log"), ("Stream", "Stream"), ("ContainerAppName", "ContainerAppName"),
                ("RevisionName", "RevisionName"), ("ContainerGroupName", "ContainerGroupName"),
                ("ContainerName", "ContainerName")),
    "system": (("Log", "Log"), ("EventType", "Type"), ("Reason", "Reason"), ("ContainerAppName", "ContainerAppName"),
               ("RevisionName", "RevisionName"), ("ReplicaName", "ReplicaName")),
}


def projection(kind: str, form: str) -> str:
    parts = ["TimeGenerated"]
    for out, name in COLUMNS[kind]:
        source = column(name, form)
        if form != "cl" and name == "Type":
            # The resource-specific table documents Type as the event severity, but Type is also every Log
            # Analytics table's built-in table-name column; keep only a real level (see system_line).
            parts.append(f"{out} = tostring({source})")
        else:
            parts.append(f"{out} = tostring(column_ifexists({kql_string(source)}, ''))")
    return "| project " + ", ".join(parts)


def build_query(kind: str, form: str, app_name: str, revision: str = "", replica: str = "", container: str = "",
                tail: int = 200, since: str = "") -> str:
    """KQL for one app. First read: the last `tail` rows of the past hour, oldest first.
    Follow-up reads (`since` = last TimeGenerated seen): everything from that moment on, oldest first."""
    table = TABLES[(kind, form)]
    col = lambda n: column(n, form)  # noqa: E731
    parts = [table, "| where TimeGenerated > ago(1h)" if not since else f"| where TimeGenerated >= datetime({since})",
             f"| where {col('ContainerAppName')} =~ {kql_string(app_name)}"]
    if revision:
        parts.append(f"| where {col('RevisionName')} == {kql_string(revision)}")
    if kind == "console":
        if replica:
            parts.append(f"| where {col('ContainerGroupName')} == {kql_string(replica)}")
        if container:
            parts.append(f"| where {col('ContainerName')} == {kql_string(container)}")
    parts.append(projection(kind, form))
    if since:
        parts += ["| order by TimeGenerated asc", f"| take {max(1, tail)}"]
    else:
        parts += ["| order by TimeGenerated desc", f"| take {max(1, tail)}", "| order by TimeGenerated asc"]
    return "\n".join(parts)


def parse_response(doc: dict) -> list[dict]:
    """Rows of the first table as dicts, with `_s` custom-column suffixes removed (Log_s -> Log)."""
    tables = (doc or {}).get("tables") or []
    if not tables:
        return []
    names = [c.get("name", "") for c in tables[0].get("columns") or []]
    names = [n[:-2] if n.endswith("_s") else n for n in names]
    return [dict(zip(names, row, strict=False)) for row in tables[0].get("rows") or []]


def is_missing_table(status: int, text: str) -> bool:
    """400 'Failed to resolve table or column expression': this table form does not exist in the workspace."""
    return status == 400 and "failed to resolve" in (text or "").lower()


def error_text(status: int, text: str) -> str:
    try:
        err = json.loads(text).get("error", {})
        return f"{status} {err.get('code', '')}: {err.get('message', '')}".strip()
    except (ValueError, AttributeError):
        return f"{status}: {(text or '')[:200]}"


def console_line(row: dict) -> str:
    """Same shape as the REST stream: {"TimeStamp": ..., "Log": ..., "Stream": ...}."""
    out = {"TimeStamp": str(row.get("TimeGenerated") or ""), "Log": str(row.get("Log") or "")}
    if row.get("Stream"):
        out["Stream"] = str(row["Stream"])
    return json.dumps(out)


def system_line(row: dict) -> str:
    """Same shape as the REST system events: TimeStamp, Type, Reason, Msg."""
    level = str(row.get("EventType") if "EventType" in row else row.get("Type") or "")
    if level in TABLES.values():   # the built-in table-name column, not an event level
        level = ""
    return json.dumps({"TimeStamp": str(row.get("TimeGenerated") or ""), "Type": level,
                       "ContainerAppName": str(row.get("ContainerAppName") or ""),
                       "RevisionName": str(row.get("RevisionName") or ""),
                       "Reason": str(row.get("Reason") or ""), "Msg": str(row.get("Log") or "")})


def to_line(kind: str, row: dict) -> str:
    return system_line(row) if kind == "system" else console_line(row)


def row_key(row: dict) -> tuple:
    return (row.get("TimeGenerated"), row.get("ContainerGroupName"), row.get("ContainerName"), row.get("Log"))


_STAMP = re.compile(r"^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:\.(\d+))?\s*(Z|[+-]\d\d:?\d\d)?$", re.I)


def parse_time(value) -> datetime | None:
    """A Log Analytics timestamp as an aware UTC datetime. They come with 0 to 7 fraction digits and a Z, which
    sort wrongly as text ('10:00:00Z' > '10:00:00.5Z') and which Python 3.10's fromisoformat does not read."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    m = _STAMP.match(str(value or "").strip())
    if not m:
        return None
    day, clock, fraction, zone = m.groups()
    zone = "+00:00" if not zone or zone.upper() == "Z" else (zone if ":" in zone else zone[:3] + ":" + zone[3:])
    try:
        stamp = datetime.fromisoformat(f"{day}T{clock}.{(fraction or '0')[:6].ljust(6, '0')}{zone}")
    except ValueError:
        return None
    return stamp.astimezone(timezone.utc)


class Dedupe:
    """Polling re-reads from the last timestamp (>=), so rows with that exact timestamp can come twice.

    Timestamps are compared as times, not text. `last` stays the raw text of the newest one, for the next query.
    """

    def __init__(self) -> None:
        self.last = ""
        self._last_at: datetime | None = None
        self._seen: set = set()

    def fresh(self, rows: list[dict]) -> list[dict]:
        out = []
        for row in rows:
            raw = row.get("TimeGenerated")
            when = parse_time(raw)
            key = row_key(row)
            if when is None:   # no usable time: only drop exact repeats
                if key in self._seen:
                    continue
            elif self._last_at is not None and (when < self._last_at or (when == self._last_at
                                                                          and key in self._seen)):
                continue
            elif self._last_at is None or when > self._last_at:
                self.last, self._last_at, self._seen = str(raw), when, set()
            self._seen.add(key)
            out.append(row)
        return out


def workspace_from_environment(env: dict) -> tuple[str, str]:
    """(destination, customerId) from a managed environment. destination: log-analytics, azure-monitor or ''."""
    cfg = (env.get("properties") or {}).get("appLogsConfiguration") or {}
    destination = str(cfg.get("destination") or "").lower()
    customer = (cfg.get("logAnalyticsConfiguration") or {}).get("customerId") or ""
    if destination == "log-analytics" or (not destination and customer):
        return "log-analytics", customer
    return destination, ""


def workspace_resource_id(diagnostic_settings: dict) -> str:
    """The first Log Analytics workspace resource id in a diagnostic settings listing."""
    for item in (diagnostic_settings or {}).get("value") or []:
        wid = (item.get("properties") or item).get("workspaceId") or ""
        if wid:
            return wid
    return ""
