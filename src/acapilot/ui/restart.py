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


# ---- start / stop of a whole app. Reuses the restart_* fields of AppInfo, so the list refresh keeps them.
POWER_STATES = ("stopping", "starting")
POWER_SETTLED = ("stopped", "started")


def power_action(app: AppInfo) -> str:
    """'start' for a stopped app, otherwise 'stop'."""
    return "start" if app.status == "STOPPED" else "stop"


def power_busy(app: AppInfo) -> bool:
    return app.restart_state in POWER_STATES


def power_prompt(app: AppInfo, action: str) -> str:
    from ..util import is_prod
    if action == "start":
        effect = ("Start: replicas are created again from the saved configuration and the app serves traffic "
                  "once they are ready.")
    else:
        effect = ("Stop: all replicas go to zero, the app stops serving traffic, configuration is kept.")
    warning = f"\n\n!  {app.env} looks like PRODUCTION." if is_prod(app.env) else ""
    return f"{action.capitalize()} app {app.name}\nin {app.env}?\n\n{effect}{warning}"


def prepare_power(app: AppInfo, action: str) -> None:
    app.restart_state = "starting" if action == "start" else "stopping"
    app.restart_revision = ""
    app.restart_started_at = time.monotonic()
    app.restart_deadline = app.restart_started_at + RESTART_TIMEOUT
    app.restart_message = f"{app.restart_state}..."


def fail_power(app: AppInfo, action: str, message: str) -> None:
    app.restart_state = "failed"
    app.restart_deadline = 0.0
    low = message.lower()
    hint = (" (you need the Contributor role on the app to start or stop it)"
            if "403" in low or "forbidden" in low or "authoriz" in low else "")
    app.restart_message = f"{action} failed: {message}{hint}"


def expire_power(app: AppInfo) -> bool:
    if app.restart_state not in POWER_STATES or time.monotonic() < app.restart_deadline:
        return False
    action = "start" if app.restart_state == "starting" else "stop"
    fail_power(app, action, f"not confirmed within {RESTART_TIMEOUT // 60} minutes")
    return True


def observe_power(app: AppInfo, running: str, revisions: list) -> bool:
    """Done when the app reports Stopped (stop) or Running with replicas (start)."""
    if app.restart_state not in POWER_STATES:
        return False
    running = (running or "").lower()
    replicas = sum(int(_p(r, "replicas") or 0) for r in revisions if _p(r, "active"))
    if app.restart_state == "stopping":
        done = running == "stopped"
    else:
        done = running != "stopped" and replicas > 0
    if not done:
        return False
    elapsed = max(0, int(time.monotonic() - app.restart_started_at))
    app.running = "Stopped" if app.restart_state == "stopping" else "Running"
    app.apply_revisions(revisions)
    word = "stopped" if app.restart_state == "stopping" else "started"
    app.restart_state = word
    app.restart_deadline = 0.0
    app.restart_message = f"{word} {now_ist():%H:%M} IST in {elapsed}s"
    return True


def poll_power(az, app: AppInfo) -> bool:
    """One status read (blocking, call from a worker thread). True when the change is confirmed."""
    running = str(((az.app(app.id).get("properties") or {}).get("runningStatus")) or "")
    return observe_power(app, running, az.revisions(app.id))
