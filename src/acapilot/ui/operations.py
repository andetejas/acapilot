"""Restart / start / stop progress, kept by app id (pure: no widgets, no Azure calls).

The app list replaces its AppInfo objects on every refresh, so progress stored on an AppInfo was lost or frozen
("stopping..." for ever). The tracker lives on the running App and survives refreshes; screens read it by app id
and copy it onto whatever AppInfo they show (`mirror`) for code that still looks at `restart_*`.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..util import IST, _p, now_ist

RESTART_TIMEOUT = 180
KINDS = ("restart", "start", "stop")
RUNNING = {"restart": "restarting", "start": "starting", "stop": "stopping"}
DONE = {"restart": "restarted", "start": "started", "stop": "stopped"}
RUNNING_STATES = tuple(RUNNING.values())
POWER_STATES = (RUNNING["stop"], RUNNING["start"])
COLORS = {"restarting": "yellow", "stopping": "yellow", "starting": "yellow", "restarted": "green",
          "stopped": "green", "started": "green", "failed": "red"}


@dataclass
class Operation:
    kind: str                     # restart | start | stop
    state: str                    # restarting/starting/stopping, then restarted/started/stopped or failed
    revision: str = ""            # restart only: the revision being restarted
    started: float = 0.0          # time.monotonic()
    deadline: float = 0.0         # 0 once settled
    baseline: list[str] = field(default_factory=list)   # restart: replica names before the restart
    baseline_restarts: int = 0    # restart: container restart count before
    message: str = ""

    @property
    def running(self) -> bool:
        return self.state in RUNNING_STATES


def _now(now: float | None) -> float:
    return time.monotonic() if now is None else now


def begin(kind: str, revision: str = "", baseline: list[str] | None = None, baseline_restarts: int = 0,
          now: float | None = None) -> Operation:
    if kind not in KINDS:
        raise ValueError(f"unknown operation {kind!r}")
    started = _now(now)
    op = Operation(kind, RUNNING[kind], revision, started, started + RESTART_TIMEOUT,
                   list(baseline or []), baseline_restarts)
    if kind == "restart":
        op.message = f"restarting {revision} · new replica 0/{max(1, len(op.baseline))} ready…"
    else:
        op.message = f"{op.state}..."
    return op


def fail(op: Operation, message: str) -> None:
    op.state, op.deadline, op.message = "failed", 0.0, message


def fail_power(op: Operation, message: str) -> None:
    low = message.lower()
    hint = (" (you need the Contributor role on the app to start or stop it)"
            if "403" in low or "forbidden" in low or "authoriz" in low else "")
    fail(op, f"{op.kind} failed: {message}{hint}")


def expire(op: Operation, now: float | None = None) -> bool:
    """Fail an operation that ran past its deadline. True when it just expired."""
    if not op.running or _now(now) < op.deadline:
        return False
    if op.kind == "restart":
        fail(op, "restart not confirmed: no new ready replica appeared within 3 minutes")
    else:
        fail_power(op, f"not confirmed within {RESTART_TIMEOUT // 60} minutes")
    return True


def observe_restart(op: Operation, results: list[tuple[dict, list[dict], str]], now: float | None = None) -> bool:
    """Update restart progress from replica reads. True when new ready replicas replaced the old ones."""
    if op.kind != "restart" or not op.running:
        return False
    replicas = next((rows for revision, rows, _ in results if revision.get("name") == op.revision), [])
    new_ready = []
    for replica in replicas:
        if replica.get("name") in op.baseline:
            continue
        containers = _p(replica, "containers") or []
        if _p(replica, "runningState") == "Running" and containers and all(c.get("ready") for c in containers):
            new_ready.append(replica)
    expected = max(1, len(op.baseline))
    if len(new_ready) < expected:
        op.message = f"restarting {op.revision} · new replica {len(new_ready)}/{expected} ready…"
        return False
    elapsed = max(0, int(_now(now) - op.started))
    newest = new_ready[-1]
    suffix = str(newest.get("name", "")).rsplit("-", 1)[-1]
    created = _p(newest, "createdTime") or ""
    try:
        created_at = datetime.fromisoformat(str(created).replace("Z", "+00:00"))
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        created_text = f" · created {created_at.astimezone(IST):%H:%M IST}"
    except ValueError:
        created_text = ""
    restart_count = sum(int(c.get("restartCount") or 0)
                        for replica in new_ready for c in (_p(replica, "containers") or []))
    op.state, op.deadline = DONE["restart"], 0.0
    op.message = (f"restarted {now_ist():%H:%M} IST in {elapsed}s · replica {suffix} ready{created_text}"
                  f" · restarts {restart_count} (before {op.baseline_restarts})")
    return True


def scale_to_zero(revisions: list) -> bool:
    """True when the active revisions may run with no replica (template scale minReplicas 0, Azure's default)."""
    active = [r for r in revisions if _p(r, "active")]
    if not active:
        return False
    return all(int(((_p(r, "template") or {}).get("scale") or {}).get("minReplicas") or 0) == 0 for r in active)


def observe_power(op: Operation, running: str, revisions: list, now: float | None = None) -> bool:
    """Stop is done when the app reports Stopped; start when it reports Running with a replica, or Running alone
    for a scale-to-zero app (it has no replica until a request arrives)."""
    if op.kind not in ("start", "stop") or not op.running:
        return False
    running = (running or "").lower()
    replicas = sum(int(_p(r, "replicas") or 0) for r in revisions if _p(r, "active"))
    idle_ok = False
    if op.kind == "stop":
        done = running == "stopped"
    else:
        idle_ok = running == "running" and replicas == 0 and scale_to_zero(revisions)
        done = running != "stopped" and (replicas > 0 or idle_ok)
    if not done:
        return False
    elapsed = max(0, int(_now(now) - op.started))
    op.state, op.deadline = DONE[op.kind], 0.0
    op.message = f"{op.state} {now_ist():%H:%M} IST in {elapsed}s"
    if idle_ok:
        op.message += " · scales to zero: no replica until a request arrives"
    return True


def kind_of(state: str, revision: str = "") -> str:
    for kind in KINDS:
        if state in (RUNNING[kind], DONE[kind]):
            return kind
    return "restart" if revision else "stop"


def from_app(app) -> Operation:
    """The operation stored in an AppInfo's restart_* fields (for the older AppInfo-based helpers)."""
    return Operation(kind_of(app.restart_state, app.restart_revision), app.restart_state, app.restart_revision,
                     app.restart_started_at, app.restart_deadline, list(app.restart_before),
                     app.restart_before_restarts, app.restart_message)


def mirror(op: Operation | None, app) -> None:
    """Copy an operation onto an AppInfo's restart_* fields (cleared when there is none)."""
    if op is None:
        app.restart_state = app.restart_revision = app.restart_message = ""
        app.restart_started_at = app.restart_deadline = 0.0
        app.restart_before, app.restart_before_restarts = [], 0
        return
    app.restart_state, app.restart_revision, app.restart_message = op.state, op.revision, op.message
    app.restart_started_at, app.restart_deadline = op.started, op.deadline
    app.restart_before, app.restart_before_restarts = list(op.baseline), op.baseline_restarts


class OperationTracker:
    """The last operation per app id, plus which watcher (one at most) follows it. Thread-safe."""

    def __init__(self) -> None:
        self._ops: dict[str, Operation] = {}
        self._watchers: dict[str, object] = {}
        self._lock = threading.RLock()

    def get(self, app_id: str) -> Operation | None:
        with self._lock:
            return self._ops.get(app_id)

    def busy(self, app_id: str) -> bool:
        op = self.get(app_id)
        return op is not None and op.running

    def running_ids(self) -> list[str]:
        with self._lock:
            return [app_id for app_id, op in self._ops.items() if op.running]

    def begin(self, app_id: str, kind: str, revision: str = "", baseline: list[str] | None = None,
              baseline_restarts: int = 0, now: float | None = None) -> Operation | None:
        """Start an operation; None when one is already running for this app."""
        with self._lock:
            if self.busy(app_id):
                return None
            op = begin(kind, revision, baseline, baseline_restarts, now)
            self._ops[app_id] = op
            return op

    def put(self, app_id: str, op: Operation) -> None:
        with self._lock:
            self._ops[app_id] = op

    def clear(self, app_id: str) -> None:
        with self._lock:
            self._ops.pop(app_id, None)

    # ---- watchers: exactly one per app id
    def claim_watch(self, app_id: str, token: object, alive: Callable[[object], bool]) -> bool:
        """Register `token` as the watcher of `app_id`. False when another live watcher already has it."""
        with self._lock:
            current = self._watchers.get(app_id)
            if current is not None and current is not token and alive(current):
                return False
            self._watchers[app_id] = token
            return True

    def release_watch(self, app_id: str, token: object) -> None:
        with self._lock:
            if self._watchers.get(app_id) is token:
                del self._watchers[app_id]

    def watcher(self, app_id: str) -> object | None:
        with self._lock:
            return self._watchers.get(app_id)
