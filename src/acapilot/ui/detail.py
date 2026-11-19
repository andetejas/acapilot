"""One app: its revisions, replicas and containers."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.widgets import DataTable, Static

from ..branding import C_ALERT, C_KEY, C_LABEL, C_SCOPE
from ..constants import STYLE
from ..models import AppInfo
from ..util import _p, age, clip, now_ist, rev_suffix, short_image
from .chrome import K9sScreen
from .describe import DescribeScreen
from .diagnose import DiagnoseScreen
from .logs import LogScreen
from .modals import ConfirmScreen
from .restart import (
    expire_power,
    expire_restart,
    fail_power,
    fail_restart,
    observe_restart,
    poll_power,
    power_action,
    power_busy,
    power_prompt,
    prepare_power,
    prepare_restart,
)


class AppScreen(K9sScreen):
    AUTO_FOCUS = "#replicas"
    HINTS = (("enter", "Logs"), ("w", "Why failing?"), ("d", "Describe"), ("x", "Shell tab"), ("R", "Restart rev"),
             ("m", "Metrics"))
    HELP_SECTION = "App detail"
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("l", "logs", "Logs"),
        Binding("d", "describe", "Describe"),
        Binding("w", "why", "Why failing?"),
        Binding("x", "shell", "Shell (new tab)"),
        Binding("X", "shell_here", "Shell here", show=False),
        Binding("R", "restart", "Restart rev"),
        Binding("T", "toggle_power", "Start/Stop app", show=False),
        Binding("m", "metrics", "Metrics & changes"),
        Binding("a", "toggle_all", "All revisions"),
        Binding("o", "portal", "Portal"),
        Binding("u", "url", "URL"),
        Binding("r", "reload", "Refresh"),
        Binding("n", "notifications", "Notifications", show=False),
    ]

    def action_notifications(self) -> None:
        self.app.show_notifications()

    def __init__(self, target: AppInfo) -> None:
        super().__init__()
        self.target = target
        self.show_all = True
        self.meta: dict[str, tuple[str, str | None, str | None]] = {}
        self._row_values: dict[str, tuple] = {}
        # Both the lock and exclusive=True on load() are needed: exclusive only cancels the previous worker, and a
        # thread worker cannot be interrupted while it waits for Azure, so two loads could still overlap.
        self._load_lock = threading.Lock()
        self._loading = False
        # Live-watch state, see _poll_live for the full picture.
        self._watching = self.target.status == "DEPLOYING" or self.target.latest != self.target.ready
        self._restart_watch_until = 0.0
        self._stable_checks = 0
        self._poll_delay = 5.0
        self._retry_at = 0.0

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        yield Static(id="info")
        with Container(id="frame"):
            yield DataTable(id="replicas", cursor_type="row")
        yield from self.footer()

    def on_mount(self) -> None:
        table = self.query_one("#replicas", DataTable)
        for label, width in (("REVISION", 26), ("ACTIVE", 6), ("TRAFFIC", 7), ("HEALTH", 9),
                             ("REPLICA", 28), ("CONTAINER", 16), ("IMAGE", 20), ("STATE", 9),
                             ("READY", 5), ("RESTARTS", 8), ("AGE", 5)):
            table.add_column(label, width=width)
        self._render_info()
        self.refresh_chrome()
        self.set_crumbs(["apps", self.target.env, self.target.name])
        self.set_frame("replicas", self.target.name)
        self._note("reading revisions and replicas... (esc cancels)")
        self.load()
        self.set_interval(5.0, self._poll_live)

    @property
    def CRUMBS(self):
        return ["apps", self.target.env, self.target.name]

    def info_rows(self):
        a = self.target
        rows = [("Subscription", self.app.context_for(a), ""),
                ("Environment", a.env, f"bold {C_SCOPE}"),
                ("App", a.name, ""),
                ("Status", a.status, STYLE.get(a.status, "")),
                ("Image", short_image(a.image), ""),
                ("Resource group", a.rg, "dim"),
                ("Latest / ready",
                 f"{clip(rev_suffix(a.latest, a.name), 14)} / {clip(rev_suffix(a.ready, a.name), 14)}",
                 f"bold {C_ALERT}" if a.latest and a.ready and a.latest != a.ready else "dim")]
        if a.fqdn:
            rows.append(("URL", f"https://{a.fqdn}", C_KEY))
        return rows

    def _render_info(self) -> None:
        a = self.target
        t = Text()
        if a.error:
            t.append(f"{a.error}\n", style=C_ALERT)
        if a.restart_state:
            color = {"restarting": "yellow", "stopping": "yellow", "starting": "yellow", "restarted": "green",
                     "stopped": "green", "started": "green", "failed": C_ALERT}.get(a.restart_state, "dim")
            t.append(f"{a.restart_message}\n", style=color)
        if a.latest and a.ready and a.latest != a.ready:
            t.append("newest revision never became ready — press w to see why, or a then l for its logs\n",
                     style=f"bold {C_LABEL}")
        elif a.status not in ("UP", "IDLE", "…"):
            t.append(f"status {a.status} — press w to see why\n", style=f"bold {C_LABEL}")
        t.append("d: service / containers / env vars / secrets", style="dim")
        self.query_one("#info", Static).update(t)

    def _note(self, message: str, style: str = "dim", preserve: bool = False) -> None:
        """One row that says what is going on, so the table is never silently empty."""
        table = self.query_one("#replicas", DataTable)
        if not preserve:
            table.clear()
            self.meta.clear()
            self._row_values.clear()
            table.add_row(Text("…", style=style), "", "", "", Text(message, style=style),
                          "", "", "", "", "", "", key="__loading__")
        self.query_one("#frame").border_subtitle = message

    @work(thread=True, exclusive=True, group="replicas", exit_on_error=False)
    def load(self) -> None:
        with self._load_lock:
            if self._loading:
                return
            self._loading = True
        try:
            self._fetch_and_render()
        finally:
            self.app.call_from_thread(self._finish_load)

    def _fetch_and_render(self) -> None:
        az, a, call = self.app.az, self.target, self.call_ui
        call(self._note, f"{len(a.active)} active revision(s), reading...", "dim", bool(a.revisions))
        try:
            a.apply_revisions(az.revisions(a.id))
            a.checked_at, a.stale = time.monotonic(), False
        except Exception as exc:
            a.status, a.error = "UNKNOWN", str(exc)
            call(self._render_info)
            call(self._note, f"could not read revisions: {exc}", C_ALERT)
            call(self.app.notify, f"{a.name}: {exc}", severity="error", timeout=15)
            call(self._watch_failed)
            return
        revs = sorted(a.revisions if self.show_all else a.active,
                      key=lambda r: _p(r, "createdTime") or "", reverse=True)
        call(self._note, f"{len(revs)} revision(s), reading active replicas...")

        def replicas_for(rev):
            if not _p(rev, "active"):
                return rev, [], ""
            try:
                return rev, az.replicas(a.id, rev["name"]), ""
            except Exception as exc:
                return rev, [], str(exc)

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(replicas_for, revs))
        call(self._fill, results)
        call(self.app.notify, f"{a.name}: {len(revs)} revision(s)"
             + (" including inactive" if self.show_all else ""), timeout=4)

    def _finish_load(self) -> None:
        with self._load_lock:
            self._loading = False

    def _begin_restart_watch(self) -> None:
        self._watching = True
        self._restart_watch_until = time.monotonic() + 180
        self._stable_checks = 0

    def _poll_live(self) -> None:
        """Runs every 5 s. Keeps the screen live while something is changing, without polling Azure for nothing.

        States (all on this screen instance):

            idle ── app DEPLOYING / latest != ready ──► watching (deploy)   re-read every 5 s until settled
            idle ── R confirmed ─► restart requested ─► watching (restart) replicas probed every 10 s
                                                         │  new replica ready  ─► restarted ✔ (stop)
                                                         │  3 min, none ready  ─► not confirmed ✖ (stop)
                                                         └  403 on the probe   ─► failed ✖ (stop)
            watching (deploy) ── 2 refreshes in a row without a deployment ─► idle

        _restart_watch_until  deadline of a restart watch (0 when none); app.restart_* holds the shown message
        _stable_checks        refreshes in a row that showed nothing changing
        _retry_at, _poll_delay back-off after a failed refresh: 5 s, doubling up to 60 s
        """
        if expire_restart(self.target):
            self._watching = False
            self._render_info()
        if self.target.restart_state == "restarting":
            if self.app.screen is self and time.monotonic() >= self._retry_at:
                self._retry_at = time.monotonic() + 10
                self._probe_restart()
            return
        if not self._watching or self.app.screen is not self or time.monotonic() < self._retry_at:
            return
        with self._load_lock:
            if self._loading:
                return
        self.load()

    def _watch_after_refresh(self) -> None:
        self._poll_delay, self._retry_at = 5.0, 0.0
        if self.target.restart_state == "restarting":
            self._watching = not expire_restart(self.target)
            self._render_info()
            return
        deploying = self.target.status == "DEPLOYING" or bool(
            self.target.latest and self.target.ready and self.target.latest != self.target.ready)
        if deploying:
            self._watching = True
            self._restart_watch_until = 0.0
            self._stable_checks = 0
        elif self._watching and self._restart_watch_until:
            if time.monotonic() >= self._restart_watch_until:
                self._restart_watch_until = 0.0
                self._watching = False
        elif self._watching:
            self._stable_checks += 1
            if self._stable_checks >= 2:
                self._watching = False

    def _watch_failed(self) -> None:
        if expire_restart(self.target):
            self._watching = False
            self._render_info()
            return
        self._retry_at = time.monotonic() + self._poll_delay
        self._poll_delay = min(self._poll_delay * 2, 60.0)

    @work(thread=True, exclusive=True, group="restart-probe", exit_on_error=False)
    def _probe_restart(self) -> None:
        try:
            replicas = self.app.az.replicas(self.target.id, self.target.restart_revision)
        except Exception as exc:
            self.call_ui(self._restart_probe_error, str(exc))
            return
        revision = {"name": self.target.restart_revision}
        self.call_ui(self._restart_probe_result, [(revision, replicas, "")])

    def _restart_probe_result(self, results) -> None:
        completed = observe_restart(self.target, results)
        self._render_info()
        if completed:
            self._watching = False
            self.load()

    def _restart_probe_error(self, message: str) -> None:
        if "403" in message or "forbidden" in message.lower() or "authorization" in message.lower():
            fail_restart(self.target, f"restart requested but readiness could not be verified: {message}")
            self._watching = False
        else:
            self.target.restart_message = (
                f"restarting {self.target.restart_revision} · readiness check failed: {message[:100]}")
        self._render_info()

    def _fill(self, results) -> None:
        self._render_info()
        self.refresh_chrome()
        table = self.query_one("#replicas", DataTable)
        selected = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value if table.row_count else None
        old_cursor = table.cursor_row
        rows: dict[str, tuple] = {}
        new_meta: dict[str, tuple[str, str | None, str | None]] = {}
        for rev, replicas, err in results:
            name = rev["name"]
            template = _p(rev, "template") or {}
            images = {c.get("name"): c.get("image", "") for c in
                      template.get("containers", []) + template.get("initContainers", [])}
            active = "yes" if _p(rev, "active") else "no"
            traffic = f"{_p(rev, 'trafficWeight') or 0}%"
            health = _p(rev, "healthState") or "-"
            health_t = Text(health, style="red" if health == "Unhealthy" else "green" if health == "Healthy" else "")
            created = age(_p(rev, "createdTime"))
            if not replicas:
                note = Text(err[:60], style="red") if err else Text(
                    "no replicas (scaled to zero)" if active == "yes" else "inactive", style="dim")
                key = f"{name}|-|-"
                first_image = next(iter(images.values()), "")
                rows[key] = (name, active, traffic, health_t, "-", note, short_image(first_image),
                             str(_p(rev, "runningState") or "-"), "-", "-", created)
                new_meta[key] = (name, None, None)
                continue
            for rep in replicas:
                containers = _p(rep, "containers") or [{"name": "-"}]
                for c in containers:
                    key = f"{name}|{rep['name']}|{c.get('name')}"
                    state = c.get("runningState") or _p(rep, "runningState") or "-"
                    restarts = int(c.get("restartCount") or 0)
                    rows[key] = (
                        name, active, traffic, health_t, rep["name"], c.get("name", "-"),
                        short_image(images.get(c.get("name")) or self.target.image),
                        Text(state, style="green" if state == "Running" else "yellow"),
                        Text("✓", style="green") if c.get("ready") else Text("✗", style="red"),
                        Text(str(restarts), style="red" if restarts else ""),
                        created)
                    new_meta[key] = (name, rep["name"], c.get("name"))
        if not rows:
            hint = ("no revisions returned — the app may have been deleted, or you lack permission"
                    if not self.show_all else "no revisions at all for this app")
            rows["__empty__"] = (Text("!", style=C_ALERT), "", "", "", Text(hint, style=C_ALERT),
                                 "", "", "", "", "", "")
        for row_key in list(table.rows):
            if row_key.value not in rows:
                table.remove_row(row_key)
                self._row_values.pop(row_key.value, None)
        for key, values in rows.items():
            previous = self._row_values.get(key)
            if key in table.rows:
                for index, value in enumerate(values):
                    if previous is None or value != previous[index]:
                        table.update_cell(key, table.ordered_columns[index].key, value)
            else:
                table.add_row(*values, key=key)
            self._row_values[key] = values
        self.meta = new_meta
        if observe_restart(self.target, results):
            self._watching = False
        self._render_info()
        if selected and selected in table.rows:
            table.move_cursor(row=table.get_row_index(selected))
        elif table.row_count:
            table.move_cursor(row=min(old_cursor, table.row_count - 1))
        self.set_frame("replicas", f"{self.target.name}{' · all revisions' if self.show_all else ''}",
                       table.row_count)
        self.query_one("#frame").border_subtitle = (
            f"{'all' if self.show_all else 'active'} revisions · updated {now_ist():%H:%M:%S IST}")
        self._watch_after_refresh()

    def _selected_meta(self, need_replica: bool = True):
        table = self.query_one("#replicas", DataTable)
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        meta = self.meta.get(key or "")
        if not meta or (need_replica and not meta[1]):
            self.app.notify("Select a row with a running replica", severity="warning")
            return None
        return meta

    @on(DataTable.RowSelected, "#replicas")
    def _enter(self) -> None:
        self.action_logs()

    def action_logs(self) -> None:
        if meta := self._selected_meta():
            self.app.push_screen(LogScreen(self.target, *meta))

    def action_shell(self) -> None:
        if meta := self._selected_meta():
            self.app.exec_into(self.target, *meta)

    def action_shell_here(self) -> None:
        if meta := self._selected_meta():
            self.app.exec_into(self.target, *meta, inline=True)

    def action_describe(self) -> None:
        meta = self._selected_meta(need_replica=False) if self.query_one("#replicas", DataTable).row_count else None
        rev = next((r for r in self.target.revisions if meta and r["name"] == meta[0]), None)
        self.app.push_screen(DescribeScreen(self.target, rev))

    def action_restart(self) -> None:
        if not self.app.guard(self.target.env, "restarting a revision"):
            return
        meta = self._selected_meta(need_replica=False)
        if not meta:
            return
        rev = meta[0]
        before = sorted({replica for revision, replica, _ in self.meta.values()
                         if revision == rev and replica})
        before_restarts = 0
        for key, values in self._row_values.items():
            revision, replica, _container = key.split("|", 2)
            if revision == rev and replica != "-":
                before_restarts += int(str(values[9]))

        def confirmed(ok: bool | None) -> None:
            if ok:
                prepare_restart(self.target, rev, before, before_restarts)
                self._render_info()
                self._restart(rev)
        self.app.push_screen(
            ConfirmScreen(f"Restart revision {rev}\nin {self.target.env}?\n\nAll its replicas will be recreated."),
            confirmed)

    POWER_POLL = 3.0

    def action_toggle_power(self) -> None:
        target = self.target
        action = power_action(target)
        if not self.app.guard(target.env, "starting" if action == "start" else "stopping"):
            return
        if power_busy(target):
            self.app.notify(f"{target.name} is still {target.restart_state}", severity="warning")
            return

        def confirmed(ok: bool | None) -> None:
            if ok:
                prepare_power(target, action)
                self._render_info()
                self._power(action)
        self.app.push_screen(ConfirmScreen(power_prompt(target, action)), confirmed)

    @work(thread=True, exclusive=True, group="power", exit_on_error=False)
    def _power(self, action: str) -> None:
        target = self.target
        try:
            (self.app.az.start_app if action == "start" else self.app.az.stop_app)(target.id)
        except Exception as exc:
            fail_power(target, action, str(exc))
            self.call_ui(self._power_failed)
            return
        while target.restart_state in ("stopping", "starting"):
            if expire_power(target):
                self.call_ui(self._power_failed)
                return
            try:
                done = poll_power(self.app.az, target)
            except Exception as exc:
                target.restart_message = f"{target.restart_state}... status check failed: {str(exc)[:80]}"
                done = False
            self.call_ui(self._render_info)
            if done:
                self.call_ui(self._power_done)
                return
            if self.closed:
                return   # the apps list resumes the watch
            time.sleep(self.POWER_POLL)

    def _power_failed(self) -> None:
        self._render_info()
        self.app.notify(self.target.restart_message, severity="error", timeout=15)

    def _power_done(self) -> None:
        self._render_info()
        self.app.notify(f"{self.target.name} {self.target.restart_state}", timeout=8)
        self.load()

    @work(thread=True, exit_on_error=False)
    def _restart(self, rev: str) -> None:
        try:
            self.app.az.restart_revision(self.target.id, rev)
            self.app.call_from_thread(self._begin_restart_watch)
            self.app.call_from_thread(self._restart_accepted)
        except Exception as exc:
            self.app.call_from_thread(self._restart_failed, str(exc))
        # Re-read the table once Azure has had a moment to create the new replica. A timer on the UI thread
        # instead of time.sleep(3) here, so this worker thread is not held for nothing.
        self.app.call_from_thread(self.set_timer, 3, self.load)

    def _restart_accepted(self) -> None:
        self.target.restart_message = (f"restart accepted · waiting for new ready replicas "
                                       f"({self.target.restart_revision})")
        self._render_info()

    def _restart_failed(self, message: str) -> None:
        fail_restart(self.target, f"restart failed: {message}")
        self._watching = False
        self._render_info()
        self.app.notify(self.target.restart_message, severity="error", timeout=15)

    def action_metrics(self) -> None:
        from .insights import InsightsScreen
        self.app.push_screen(InsightsScreen(self.target))

    def action_why(self) -> None:
        self.app.push_screen(DiagnoseScreen(self.target))

    def action_toggle_all(self) -> None:
        self.show_all = not self.show_all
        self._note("loading all revisions…" if self.show_all else "loading active revisions…")
        self.load()

    def action_reload(self) -> None:
        self.load()

    def action_portal(self) -> None:
        self.app.open_portal(self.target)

    def action_url(self) -> None:
        self.app.open_url(self.target)
