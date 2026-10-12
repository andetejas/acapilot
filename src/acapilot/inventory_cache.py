"""Small, identity-scoped cache of non-secret app inventory for fast startup."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time

SCHEMA = 1
MAX_BYTES = 20_000_000
MAX_AGE = 30 * 24 * 60 * 60
FIELDS = ("id", "name", "env", "rg", "sub", "location", "prov", "running", "latest", "ready", "fqdn",
          "event_stream", "image", "env_type", "container_count", "deployed_by")


def _path() -> str:
    return os.path.join(os.path.expanduser("~"), ".acapilot", "apps-cache.json")


def _scope(identity: str, subscription_filter: list[str]) -> str:
    raw = json.dumps([identity, sorted(x.lower() for x in subscription_filter)], separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def load(identity: str, subscription_filter: list[str]) -> dict | None:
    if not identity or identity == "-":
        return None
    try:
        path = _path()
        if os.path.getsize(path) > MAX_BYTES:
            return None
        with open(path, encoding="utf-8") as fh:
            document = json.load(fh)
        entry = document.get("entries", {}).get(_scope(identity, subscription_filter))
        if document.get("schema") != SCHEMA or not isinstance(entry, dict):
            return None
        if time.time() - float(entry.get("saved_at", 0)) > MAX_AGE:
            return None
        if not isinstance(entry.get("apps"), list):
            return None
        return entry
    except (OSError, ValueError, TypeError):
        return None


def save(identity: str, subscription_filter: list[str], subscription_ids: list[str], apps) -> bool:
    if not identity or identity == "-":
        return False
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, encoding="utf-8") as fh:
            document = json.load(fh)
    except (OSError, ValueError, TypeError):
        document = {"schema": SCHEMA, "entries": {}}
    entries = document.get("entries") if document.get("schema") == SCHEMA else {}
    if not isinstance(entries, dict):
        entries = {}
    snapshot = []
    for app in apps:
        item = {field: getattr(app, field) for field in FIELDS}
        item.update(status=app.status, replicas=app.replicas, deployed=app.deployed)
        snapshot.append(item)
    key = _scope(identity, subscription_filter)
    previous = entries.get(key, {})
    if previous.get("apps") == snapshot and previous.get("subscription_ids") == list(subscription_ids):
        return True
    entries[key] = {"saved_at": time.time(), "subscription_ids": list(subscription_ids), "apps": snapshot}
    if len(entries) > 12:
        entries = dict(sorted(entries.items(), key=lambda pair: pair[1].get("saved_at", 0), reverse=True)[:12])
    document = {"schema": SCHEMA, "entries": entries}
    payload = json.dumps(document, separators=(",", ":"))
    if len(payload.encode("utf-8")) > MAX_BYTES:
        return True  # Skip oversized snapshots without retrying the serialization on every refresh.
    fd, temp_path = tempfile.mkstemp(prefix="apps-cache-", suffix=".tmp", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
        try:
            os.chmod(temp_path, 0o600)
        except OSError:
            pass
        os.replace(temp_path, path)
        return True
    finally:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass
