"""Append-only-by-convention local action audit; records metadata, never operation payloads.

A guardrail and a record for the person at the keyboard, not enforcement: the file sits in the user's own profile.
It rotates at MAX_BYTES and keeps KEEP_FILES older files."""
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
MAX_BYTES = 5 * 1024 * 1024   # the log is rotated once it grows past this size
KEEP_FILES = 3                # audit.jsonl.1 .. audit.jsonl.3 are kept; older ones are removed


def default_path() -> str:
    return os.environ.get("ACAPILOT_AUDIT_PATH") or os.path.join(
        os.path.expanduser("~"), ".acapilot", "audit.jsonl")


def _safe_resource(resource: str) -> str:
    text = str(resource or "")
    return text if _SAFE.fullmatch(text) else "redacted"


def _safe_actor(actor: str | None) -> str:
    text = str(actor or "").strip()
    return text if _ACTOR.fullmatch(text) else "unknown"


def _rotate(target: str) -> None:
    """audit.jsonl -> audit.jsonl.1 -> .2 -> .3; the oldest file is dropped."""
    oldest = f"{target}.{KEEP_FILES}"
    if os.path.exists(oldest):
        os.remove(oldest)
    for number in range(KEEP_FILES - 1, 0, -1):
        source = f"{target}.{number}"
        if os.path.exists(source):
            os.replace(source, f"{target}.{number + 1}")
    os.replace(target, f"{target}.1")


def append(event: dict, path: str | None = None) -> None:
    target = path or default_path()
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    line = json.dumps(event, ensure_ascii=True, separators=(",", ":")) + "\n"
    with _APPEND_LOCK:
        try:
            if os.path.getsize(target) >= MAX_BYTES:
                _rotate(target)
        except OSError:
            pass   # no file yet, or it could not be rotated: keep appending to it
        with open(target, "a", encoding="utf-8", newline="\n") as fh:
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
    # oldest rotated file first, so the result stays in time order
    files = [f"{target}.{n}" for n in range(KEEP_FILES, 0, -1)] + [target]
    files = [name for name in files if os.path.exists(name)]
    cutoff = datetime.now(timezone.utc) - since
    records = []
    for name in files:
        with open(name, encoding="utf-8") as fh:
            _collect(fh, cutoff, records)
    return records


def _collect(fh, cutoff, records: list) -> None:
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
