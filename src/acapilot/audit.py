"""Append-only-by-convention local action audit; records metadata, never operation payloads."""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone

SCHEMA_VERSION = 1
_SAFE = re.compile(r"^[A-Za-z0-9._:/-]{1,512}$")
_ACTOR = re.compile(r"^[A-Za-z0-9._@:-]{1,256}$")
_ACTIONS = {"restart", "start", "stop", "shell", "edit_environment_variables", "secret_read"}
_FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
_APPEND_LOCK = threading.Lock()


def default_path() -> str:
    return os.environ.get("ACAPILOT_AUDIT_PATH") or os.path.join(
        os.path.expanduser("~"), ".acapilot", "audit.jsonl")


def _safe_resource(resource: str) -> str:
    text = str(resource or "")
    return text if _SAFE.fullmatch(text) else "redacted"


def _safe_actor(actor: str | None) -> str:
    text = str(actor or "").strip()
    return text if _ACTOR.fullmatch(text) else "unknown"


def append(event: dict, path: str | None = None) -> None:
    target = path or default_path()
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    line = json.dumps(event, ensure_ascii=True, separators=(",", ":")) + "\n"
    with _APPEND_LOCK, open(target, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)


def intent(resource: str, action: str, changed_fields=(), policy_decision: str = "allow",
           actor: str = "", path: str | None = None) -> str:
    """Durably append a sanitized intent before a mutation; raises if it cannot be recorded."""
    if action not in _ACTIONS:
        raise ValueError("unsupported audit action")
    event_id = str(uuid.uuid4())
    fields = sorted({str(field) for field in changed_fields if _FIELD.fullmatch(str(field))})
    append({
        "schema_version": SCHEMA_VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "event_id": event_id,
        "phase": "intent",
        "resource": _safe_resource(resource),
        "actor": _safe_actor(actor),
        "action": action,
        "changed_fields": fields,
        "policy_decision": policy_decision if policy_decision in ("allow", "deny") else "unknown",
        "outcome": "pending",
    }, path)
    return event_id


def outcome(event_id: str, resource: str, action: str, result: str, actor: str = "",
            path: str | None = None) -> None:
    """Append a completion record with a bounded outcome label."""
    if action not in _ACTIONS:
        raise ValueError("unsupported audit action")
    if result not in ("succeeded", "failed", "uncertain", "blocked", "cancelled"):
        result = "failed"
    append({
        "schema_version": SCHEMA_VERSION,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "event_id": str(event_id),
        "phase": "outcome",
        "resource": _safe_resource(resource),
        "actor": _safe_actor(actor),
        "action": action,
        "changed_fields": [],
        "policy_decision": "allow" if result not in ("blocked", "cancelled") else "deny",
        "outcome": result,
    }, path)


def blocked(resource: str, action: str, actor: str = "", path: str | None = None) -> None:
    """Append an attempted but policy-blocked action."""
    event_id = intent(resource, action, policy_decision="deny", actor=actor, path=path)
    outcome(event_id, resource, action, "blocked", actor=actor, path=path)


def read(since: timedelta = timedelta(days=7), path: str | None = None) -> list[dict]:
    target = path or default_path()
    if not os.path.exists(target):
        return []
    cutoff = datetime.now(timezone.utc) - since
    records = []
    with open(target, encoding="utf-8") as fh:
        for line in fh:
            try:
                row = json.loads(line)
                stamp = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
                if (row.get("schema_version") == SCHEMA_VERSION and stamp >= cutoff
                        and row.get("phase") in ("intent", "outcome") and row.get("action") in _ACTIONS
                        and row.get("outcome") in ("pending", "succeeded", "failed", "uncertain", "blocked",
                                                   "cancelled")):
                    records.append({
                        "timestamp": stamp.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
                            "+00:00", "Z"),
                        "action": row["action"],
                        "outcome": row["outcome"],
                        "resource": _safe_resource(row.get("resource", "")),
                        "phase": row["phase"],
                        "event_id": str(row.get("event_id", "")),
                        "schema_version": SCHEMA_VERSION,
                    })
            except (ValueError, KeyError, TypeError):
                continue
    return records


def parse_duration(value: str) -> timedelta:
    match = re.fullmatch(r"(\d+)([hdw])", value.strip().lower())
    if not match:
        raise ValueError("duration must use hours, days or weeks (for example 7d)")
    count = int(match.group(1))
    if count < 1:
        raise ValueError("duration must be at least 1")
    try:
        return timedelta(**{"h": {"hours": count}, "d": {"days": count}, "w": {"weeks": count}}[match.group(2)])
    except OverflowError as exc:
        raise ValueError("duration is too large") from exc
