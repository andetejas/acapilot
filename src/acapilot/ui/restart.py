"""Shared restart lifecycle state used by the app list and revision screen."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from ..models import AppInfo
from ..util import IST, _p, now_ist

RESTART_TIMEOUT = 180


def prepare_restart(app: AppInfo, revision: str, replicas: list[str], before_restarts: int = 0) -> None:
    app.restart_state = "restarting"
    app.restart_revision = revision
    app.restart_started_at = time.monotonic()
    app.restart_deadline = app.restart_started_at + RESTART_TIMEOUT
    app.restart_before = list(replicas)
    app.restart_before_restarts = before_restarts
    expected = max(1, len(replicas))
    app.restart_message = f"restarting {revision} · new replica 0/{expected} ready…"


def fail_restart(app: AppInfo, message: str) -> None:
    app.restart_state = "failed"
    app.restart_deadline = 0.0
    app.restart_message = message


def expire_restart(app: AppInfo) -> bool:
    if app.restart_state != "restarting" or time.monotonic() < app.restart_deadline:
        return False
    fail_restart(app, "restart not confirmed: no new ready replica appeared within 3 minutes")
    return True


def observe_restart(app: AppInfo, results: list[tuple[dict, list[dict], str]]) -> bool:
    """Update progress from the normal replica refresh, avoiding extra Azure polling calls."""
    if app.restart_state != "restarting":
        return False
    replicas = next((rows for revision, rows, _ in results
                     if revision.get("name") == app.restart_revision), [])
    new_ready = []
    for replica in replicas:
        if replica.get("name") in app.restart_before:
            continue
        containers = _p(replica, "containers") or []
        if _p(replica, "runningState") == "Running" and containers and all(c.get("ready") for c in containers):
            new_ready.append(replica)
    expected = max(1, len(app.restart_before))
    if len(new_ready) >= expected:
        elapsed = max(0, int(time.monotonic() - app.restart_started_at))
        newest = new_ready[-1]
        suffix = str(newest.get("name", "")).rsplit("-", 1)[-1]
        created = _p(newest, "createdTime") or ""
        try:
            created_at = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            created_at = created_at.astimezone(IST)
            created_text = f" · created {created_at:%H:%M IST}"
        except ValueError:
            created_text = ""
        restart_count = sum(int(c.get("restartCount") or 0)
                            for replica in new_ready for c in (_p(replica, "containers") or []))
        app.restart_state = "restarted"
        app.restart_deadline = 0.0
        app.restart_message = (f"restarted {now_ist():%H:%M} IST in {elapsed}s · replica {suffix} ready"
                               f"{created_text} · restarts {restart_count} (before "
                               f"{app.restart_before_restarts})")
        return True
    app.restart_message = f"restarting {app.restart_revision} · new replica {len(new_ready)}/{expected} ready…"
    return False
