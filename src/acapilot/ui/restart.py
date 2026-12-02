"""Restart / start / stop for the app list and the revision screen.

Progress lives in the App's OperationTracker (operations.py), keyed by app id, so a list refresh that replaces the
AppInfo objects cannot freeze it. `OperationFlows` is the screen side: confirm, call Azure, and follow the change
with exactly one watcher per app id. The AppInfo-based helpers below are kept for older callers and tests.
"""
from __future__ import annotations

import time

from textual import work
from textual.worker import get_current_worker

from .. import azure as azure_module
from ..models import AppInfo
from ..util import _p, is_prod
from . import operations as ops
from .modals import ConfirmScreen
from .operations import POWER_STATES, RESTART_TIMEOUT, Operation, OperationTracker  # noqa: F401  (re-exported)

POWER_SETTLED = ("stopped", "started")


def production_warning(env: str) -> str:
    """The line every write confirmation adds in an environment that looks like production."""
    return f"\n\n!  {env} looks like PRODUCTION." if is_prod(env) else ""


# ---- AppInfo-based helpers (state in AppInfo.restart_*); the screens use the tracker instead
def prepare_restart(app: AppInfo, revision: str, replicas: list[str], before_restarts: int = 0) -> None:
    ops.mirror(ops.begin("restart", revision, replicas, before_restarts, now=time.monotonic()), app)


def fail_restart(app: AppInfo, message: str) -> None:
    op = ops.from_app(app)
    ops.fail(op, message)
    ops.mirror(op, app)


def expire_restart(app: AppInfo) -> bool:
    if app.restart_state != "restarting":
        return False
    op = ops.from_app(app)
    expired = ops.expire(op, now=time.monotonic())
    ops.mirror(op, app)
    return expired


def observe_restart(app: AppInfo, results: list[tuple[dict, list[dict], str]]) -> bool:
    if app.restart_state != "restarting":
        return False
    op = ops.from_app(app)
    done = ops.observe_restart(op, results, now=time.monotonic())
    ops.mirror(op, app)
    return done


def power_action(app: AppInfo) -> str:
    """'start' for a stopped app, otherwise 'stop'."""
    return "start" if app.status == "STOPPED" else "stop"


def power_busy(app: AppInfo) -> bool:
    return app.restart_state in POWER_STATES


def power_prompt(app: AppInfo, action: str) -> str:
    if action == "start":
        effect = ("Start: replicas are created again from the saved configuration and the app serves traffic "
                  "once they are ready.")
    else:
        effect = ("Stop: all replicas go to zero, the app stops serving traffic, configuration is kept.")
    return f"{action.capitalize()} app {app.name}\nin {app.env}?\n\n{effect}{production_warning(app.env)}"


def restart_prompt(app: AppInfo, revision: str, active: bool = True) -> str:
    what = "active revision" if active else "revision"
    return (f"Restart {what} {revision}\nin {app.env}?\n\nAll its replicas will be recreated."
            f"{production_warning(app.env)}")


def prepare_power(app: AppInfo, action: str) -> None:
    ops.mirror(ops.begin(action, now=time.monotonic()), app)


def fail_power(app: AppInfo, action: str, message: str) -> None:
    op = ops.from_app(app)
    op.kind = action
    ops.fail_power(op, message)
    ops.mirror(op, app)


def expire_power(app: AppInfo) -> bool:
    if app.restart_state not in POWER_STATES:
        return False
    op = ops.from_app(app)
    expired = ops.expire(op, now=time.monotonic())
    ops.mirror(op, app)
    return expired


def apply_power_result(app: AppInfo, op: Operation | None, revisions: list) -> None:
    """A confirmed start / stop: the app's running status and revisions as Azure reported them."""
    if op is not None and op.state in POWER_SETTLED:
        app.running = "Stopped" if op.state == "stopped" else "Running"
    app.apply_revisions(revisions)
    app.checked_at, app.stale = time.monotonic(), False


def observe_power(app: AppInfo, running: str, revisions: list) -> bool:
    if app.restart_state not in POWER_STATES:
        return False
    op = ops.from_app(app)
    done = ops.observe_power(op, running, revisions, now=time.monotonic())
    ops.mirror(op, app)
    if done:
        apply_power_result(app, op, revisions)
    return done


def read_running(az, app_id: str) -> str:
    return str(((az.app(app_id).get("properties") or {}).get("runningStatus")) or "")


def poll_power(az, app: AppInfo) -> bool:
    """One status read (blocking, call from a worker thread). True when the change is confirmed."""
    return observe_power(app, read_running(az, app.id), az.revisions(app.id))


def _worker_alive(worker) -> bool:
    return not (worker.is_cancelled or worker.is_finished)


def _forbidden(message: str) -> bool:
    low = message.lower()
    return "403" in low or "forbidden" in low or "authorization" in low


class OperationFlows:
    """Mixin for screens that restart, start or stop apps. Needs `self.app.operations` (an OperationTracker).

    Watchers are thread workers of the screen that started them. They stop when cancelled or when that screen is
    no longer attached, and the tracker allows one live watcher per app id, so resuming a screen never adds more.
    """

    RESTART_POLL = 10.0   # seconds between replica reads while a revision restarts
    POWER_POLL = 3.0      # seconds between status reads while an app stops or starts
    WAIT_STEP = 0.2       # waits are taken in steps this long so a cancelled watcher ends promptly

    @property
    def operations(self) -> OperationTracker:
        return self.app.operations

    def operation_for(self, app_id: str) -> Operation | None:
        return self.app.operations.get(app_id)

    # ---- guards shared by R and T
    def refuse_if_busy(self, app_id: str, name: str) -> bool:
        op = self.operations.get(app_id)
        if op is not None and op.running:
            self.app.notify(f"{name} is still {op.state}; wait until it finishes", severity="warning")
            return True
        return False

    def confirm_power(self, target: AppInfo, wanted: str = "") -> None:
        """T (wanted ''): the action the app's state offers. :start / :stop: exactly that verb, or a notice when the
        app is already in that state."""
        action = power_action(target)
        if wanted and wanted != action:
            state = "running" if wanted == "start" else "stopped"
            self.app.notify(f"{target.name} is already {state}; nothing to {wanted}", timeout=5)
            return
        if not self.app.guard(target.env, "starting" if action == "start" else "stopping", resource=target.id):
            return
        if self.refuse_if_busy(target.id, target.name):
            return
        app_id, name = target.id, target.name

        def confirmed(ok: bool | None) -> None:
            if not ok:
                return
            if self.operations.begin(app_id, action) is None:
                self.refuse_if_busy(app_id, name)
                return
            self.app.operation_changed(app_id)
            self._run_power(app_id, name, action, target.env)
        self.app.push_screen(ConfirmScreen(power_prompt(target, action)), confirmed)

    def confirm_restart(self, target: AppInfo, revision: str, baseline: list[str] | None = None,
                        baseline_restarts: int = 0, active: bool = True) -> None:
        """Ask, then restart `revision`. baseline None: the current replicas are read from Azure first."""
        if not self.app.guard(target.env, "restarting a revision", resource=target.id):
            return
        if self.refuse_if_busy(target.id, target.name):
            return
        app_id, name = target.id, target.name

        def confirmed(ok: bool | None) -> None:
            if not ok:
                return
            if self.operations.begin(app_id, "restart", revision, baseline or [], baseline_restarts) is None:
                self.refuse_if_busy(app_id, name)
                return
            self.app.operation_changed(app_id)
            self._run_restart(app_id, revision, baseline is None, target.env)
        self.app.push_screen(ConfirmScreen(restart_prompt(target, revision, active)), confirmed)

    # ---- workers
    def _op_report(self, app_id: str, toast: str = "", severity: str = "information", revisions=None,
                timeout: float | None = None) -> None:
        """From a worker thread: tell every screen the operation changed, optionally with a toast."""
        try:
            self.app.call_from_thread(self.app.operation_changed, app_id, toast, severity, revisions, timeout)
        except RuntimeError:
            pass   # the app is shutting down

    @work(thread=True, group="operation", exit_on_error=False)
    def _run_restart(self, app_id: str, revision: str, read_baseline: bool, env: str) -> None:
        az, op = self.app.az, self.operations.get(app_id)
        if op is None:
            return
        if read_baseline:
            try:
                before = az.replicas(app_id, revision)
            except Exception as exc:
                ops.fail(op, f"restart aborted; could not read current replicas: {exc}")
                self._op_report(app_id, op.message, "error", timeout=15)
                return
            op.baseline = [r.get("name", "") for r in before if r.get("name")]
            op.baseline_restarts = sum(int(c.get("restartCount") or 0)
                                       for r in before for c in (_p(r, "containers") or []))
            op.message = f"restarting {revision} · new replica 0/{max(1, len(op.baseline))} ready…"
            self._op_report(app_id)
        try:
            event_id = self.app.audit_intent(app_id, "restart", env=env, notify=self.app.call_from_thread)
            if not event_id:
                ops.fail(op, "restart aborted: local audit intent could not be recorded")
                self._op_report(app_id, op.message, "error", timeout=15)
                return
            az.restart_revision(app_id, revision)
        except Exception as exc:
            if "event_id" in locals():
                result = "uncertain" if isinstance(exc, azure_module.AzureWriteUncertain) else "failed"
                self.app.audit_outcome(event_id, app_id, "restart", result, notify=self.app.call_from_thread)
            ops.fail(op, f"restart failed: {exc}")
            self._op_report(app_id, op.message, "error", timeout=15)
            return
        self.app.audit_outcome(event_id, app_id, "restart", "succeeded", notify=self.app.call_from_thread)
        if op.running:
            op.message = f"restart accepted · waiting for new ready replicas ({revision})"
        self._op_report(app_id, op.message, timeout=8)
        try:
            self.app.call_from_thread(self.ensure_operation_watch, app_id)
        except RuntimeError:
            pass

    @work(thread=True, group="operation", exit_on_error=False)
    def _run_power(self, app_id: str, name: str, action: str, env: str) -> None:
        op = self.operations.get(app_id)
        if op is None:
            return
        try:
            event_id = self.app.audit_intent(app_id, action, env=env, notify=self.app.call_from_thread)
            if not event_id:
                ops.fail_power(op, "local audit intent could not be recorded")
                self._op_report(app_id, op.message, "error", timeout=15)
                return
            (self.app.az.start_app if action == "start" else self.app.az.stop_app)(app_id)
        except Exception as exc:
            if "event_id" in locals():
                result = "uncertain" if isinstance(exc, azure_module.AzureWriteUncertain) else "failed"
                self.app.audit_outcome(event_id, app_id, action, result, notify=self.app.call_from_thread)
            ops.fail_power(op, str(exc))
            self._op_report(app_id, op.message, "error", timeout=15)
            return
        self.app.audit_outcome(event_id, app_id, action, "succeeded", notify=self.app.call_from_thread)
        self._op_report(app_id, f"{action} accepted for {name}; waiting for Azure", timeout=6)
        try:
            self.app.call_from_thread(self.ensure_operation_watch, app_id)
        except RuntimeError:
            pass

    def ensure_operation_watch(self, app_id: str) -> None:
        """Follow a running operation unless a live watcher already does (on this or another screen)."""
        if not self.operations.busy(app_id):
            return
        current = self.operations.watcher(app_id)
        if current is not None and _worker_alive(current):
            return
        # Registered here, on the UI thread, before its thread starts: a second call right after sees it.
        worker = self._operation_watch(app_id)
        self.operations.claim_watch(app_id, worker, _worker_alive)

    def _watch_alive(self) -> bool:
        worker = get_current_worker()
        return not worker.is_cancelled and self.is_attached and not getattr(self, "closed", False)

    def _watch_wait(self, seconds: float) -> bool:
        """Sleep `seconds` in WAIT_STEP steps. False as soon as the watcher should stop."""
        end = time.monotonic() + seconds
        while self._watch_alive():
            left = end - time.monotonic()
            if left <= 0:
                return True
            time.sleep(min(self.WAIT_STEP, left))
        return False

    @work(thread=True, group="operation-watch", exit_on_error=False)
    def _operation_watch(self, app_id: str) -> None:
        worker = get_current_worker()
        tracker = self.operations
        if tracker.watcher(app_id) is not worker:
            return   # replaced before it started
        try:
            while self._watch_alive():
                op = tracker.get(app_id)
                if op is None or not op.running:
                    return
                if ops.expire(op):
                    self._op_report(app_id, op.message, "error", timeout=15)
                    return
                if op.kind == "restart":
                    if not self._watch_wait(self.RESTART_POLL) or self._poll_restart(app_id):
                        return
                elif self._poll_power(app_id) or not self._watch_wait(self.POWER_POLL):
                    return
        finally:
            tracker.release_watch(app_id, worker)

    def _poll_restart(self, app_id: str) -> bool:
        """One replica read. True when the watch is over."""
        op = self.operations.get(app_id)   # looked up again: the operation may have been replaced meanwhile
        if op is None or not op.running or op.kind != "restart":
            return True
        try:
            replicas = self.app.az.replicas(app_id, op.revision)
        except Exception as exc:
            message = str(exc)
            if _forbidden(message):
                ops.fail(op, f"restart requested but readiness could not be verified: {message}")
                self._op_report(app_id, op.message, "error", timeout=15)
                return True
            op.message = f"restarting {op.revision} · readiness check failed: {message[:100]}"
            self._op_report(app_id)
            return False
        completed = ops.observe_restart(op, [({"name": op.revision}, replicas, "")])
        self._op_report(app_id, op.message if completed else "", timeout=10)
        return completed

    def _poll_power(self, app_id: str) -> bool:
        """One status read. True when the watch is over."""
        op = self.operations.get(app_id)
        if op is None or not op.running or op.kind == "restart":
            return True
        try:
            running = read_running(self.app.az, app_id)
            revisions = self.app.az.revisions(app_id)
        except Exception as exc:
            op.message = f"{op.state}... status check failed: {str(exc)[:80]}"
            self._op_report(app_id)
            return False
        if ops.observe_power(op, running, revisions):
            name = app_id.rstrip("/").rsplit("/", 1)[-1]
            self._op_report(app_id, f"{name} {op.state}", revisions=revisions, timeout=8)
            return True
        self._op_report(app_id)
        return False
