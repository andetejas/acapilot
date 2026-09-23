"""The main list: every container app with its status."""
from __future__ import annotations

import time
import zlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.widgets import DataTable, Input, Static

from .. import __version__ as VERSION
from ..branding import C_ALERT, C_LABEL, C_OK, C_SCOPE
from ..constants import APPS_QUERY, OK_STATES, PENDING, SEVERITY, STYLE
from ..models import AppInfo
from ..util import deployed_text, short_image
from .chrome import Crumbs, K9sScreen
from .describe import DescribeScreen
from .detail import AppScreen
from .diagnose import DiagnoseScreen
from .modals import ContextScreen, HelpScreen


class AppsScreen(K9sScreen):
    AUTO_FOCUS = "#apps"
    CRUMBS = ["apps"]
    HINTS = (("enter", "Open"), ("w", "Why failing?"), ("e", "Environment"), ("d", "Describe"), ("p", "Problems"),
             ("l", "Logs"), ("/", "Filter"), (":", "Command"), ("g", "Subscriptions"),
             ("L", "Login"), ("K", "Logout"), ("U", "Upgrade"), ("r", "Refresh"), ("?", "Help"))
    BINDINGS = [
        Binding("l", "logs", "Logs"),
        Binding("d", "describe", "Describe"),
        Binding("w", "why", "Why failing?"),
        Binding("x", "shell", "Shell (new tab)"),
        Binding("X", "shell_here", "Shell here", show=False),
        Binding("slash", "filter", "Filter"),
        Binding("e", "cycle_env", "Env"),
        Binding("g", "context", "Subscriptions"),
        Binding("L", "login", "Login", show=False),
        Binding("K", "logout", "Logout", show=False),
        Binding("U", "upgrade", "Upgrade", show=False),
        Binding("p", "problems", "Problems"),
        Binding("o", "portal", "Portal"),
        Binding("u", "url", "URL"),
        Binding("r", "reload", "Refresh"),
        Binding("escape", "clear_filter", "Clear", show=False),
        Binding("colon", "command", "Command", show=False),
        Binding("question_mark", "help", "Help", show=False),
        Binding("q", "app.quit", "Quit"),
        *[Binding(str(i), f"env_slot({i})", "", show=False) for i in range(10)],
    ]

    def __init__(self, env_filter: str = "") -> None:
        super().__init__()
        self.all_apps: list[AppInfo] = []
        self.by_id: dict[str, AppInfo] = {}
        self.envs: list[str] = []
        self.env_choice = ""
        self.env_hint = env_filter.lower()
        self.query_text = ""
        self.problems_only = False
        self.command_mode = False
        self.pending = 0
        self._dirty = False
        self._status_dirty = False
        self.last_loaded = ""
        self.sub_ids: list[str] | None = None
        self._updates: deque[AppInfo] = deque()   # filled by worker threads, drained on the UI thread
        self._last_load = 0.0

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        yield Input(placeholder="filter by app, environment or status… (esc clears)", id="filter")
        with Container(id="frame"):
            yield DataTable(id="apps", cursor_type="row")
        yield Static("", id="statusbar")
        yield Crumbs(id="crumbs-bar")

    def on_mount(self) -> None:
        table = self.query_one("#apps", DataTable)
        for label, key, width in (("STATUS", "status", 10), ("ENVIRONMENT", "env", 22), ("APP", "name", 26),
                                  ("REPLICAS", "replicas", 8), ("IMAGE", "image", 30),
                                  ("DEPLOYED", "deployed", 24), ("NOTE", "detail", None)):
            table.add_column(label, key=key, width=width)
        table.focus()
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
        self.set_frame("apps", "all", 0)
        self._last_load = time.monotonic()
        self.load()
        self.set_interval(2.0, self._tick)   # checks the (adaptive) refresh interval, see _loaded
        self.set_interval(0.4, self._flush)

    def on_screen_resume(self) -> None:
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)

    def _tick(self) -> None:
        due = time.monotonic() - self._last_load >= self.app.refresh_secs
        if due and self.app.screen is self and self.pending == 0:
            self._last_load = time.monotonic()
            self.load()

    # ---- data loading
    def _status_targets(self) -> list[AppInfo]:
        """Apps whose revisions we actually need: the environment on screen."""
        if self.env_choice:
            return [a for a in self.all_apps if a.env == self.env_choice]
        return list(self.all_apps)

    PROBLEM_REFRESH = 60  # seconds between revision reads for apps that are not UP or IDLE

    def _plan_status_reads(self, refresh_all: bool = False) -> tuple[list[AppInfo], list[AppInfo]]:
        """Which apps need their revisions read now: (must, optional).

        One call per app per refresh is what drives Azure into 429 on large subscriptions, so revisions are read
        only when the list shows a change, the status is unknown, or the last read is old enough. Healthy apps
        are re-read every `status_refresh` seconds, spread over time; apps with a problem every minute.
        """
        now = time.monotonic()
        max_age = max(60, int(getattr(self.app.config, "status_refresh", 300)))
        must, optional = [], []
        for a in self._status_targets():
            if refresh_all or a.status == PENDING or not a.checked_at:
                must.append(a)
                continue
            if a.status in OK_STATES and not a.stale:
                jitter = 0.8 + 0.4 * (zlib.crc32(a.id.encode()) % 1000) / 1000  # spreads re-reads over time
                limit = max_age * jitter
            else:
                limit = self.PROBLEM_REFRESH
            if now - a.checked_at >= limit:
                optional.append(a)
        optional.sort(key=lambda a: a.checked_at)
        return must, optional

    @work(thread=True, exclusive=True, group="status", exit_on_error=False)
    def fetch_statuses(self, refresh_all: bool = False) -> None:
        az, call = self.app.az, self.app.call_from_thread
        must, optional = self._plan_status_reads(refresh_all)
        throttled = getattr(az, "throttled_recently", lambda *a: False)
        if optional and throttled(60):
            optional = []  # Azure is refusing calls: keep the last known status and read it later
        targets = must + optional
        if not targets:
            call(self._loaded, 0.0)
            return
        call(self._set_pending, len(targets))
        optional_ids = {a.id for a in optional}

        def fetch(app: AppInfo) -> None:
            if app.id in optional_ids and throttled(15):
                self._updates.append(app)   # skipped this round; counts as done for the progress bar
                return
            try:
                app.apply_revisions(az.revisions(app.id))
                app.checked_at, app.stale = time.monotonic(), False
            except Exception as exc:
                if app.status in (PENDING, "UNKNOWN"):
                    app.status, app.error = "UNKNOWN", str(exc)
                else:  # keep the last known status, marked as older, instead of flipping to UNKNOWN
                    app.stale, app.error = True, str(exc)
                app.checked_at = time.monotonic()
            self._updates.append(app)

        started = time.time()
        with ThreadPoolExecutor(max_workers=self.app.parallel) as pool:
            list(pool.map(fetch, targets))
        call(self._loaded, time.time() - started)

    def _set_pending(self, count: int) -> None:
        self.pending = count
        self._update_statusbar()

    @work(thread=True, exclusive=True, group="apps", exit_on_error=False)
    def load(self, force: bool = False) -> None:
        az = self.app.az
        call = self.app.call_from_thread
        call(self.app._pet_react, "working", 60.0)
        call(self._set_status_message, "loading container apps…")
        try:
            if self.sub_ids is None:
                subs = az.subscriptions()
                wanted = [s.lower() for s in self.app.subscription_filter]
                self.sub_ids = [s["subscriptionId"] for s in subs if not wanted
                                or s["subscriptionId"].lower() in wanted
                                or s.get("displayName", "").lower() in wanted]
            rows = az.graph(APPS_QUERY, self.sub_ids) if self.sub_ids else []
        except Exception as exc:
            call(self.app._pet_react, "error", 5.0)
            call(self.app.notify, f"Could not list apps: {exc}", severity="error", timeout=15)
            call(self._set_status_message, f"error: {exc}")
            return

        previous = self.by_id
        apps = sorted((AppInfo.from_graph(r) for r in rows), key=lambda a: (a.env, a.name))
        for a in apps:  # keep last known status while refreshing, avoids flicker
            if a.id in previous:
                old = previous[a.id]
                a.status, a.replicas, a.revisions, a.error = old.status, old.replicas, old.revisions, old.error
                a.stale = old.stale
                # unchanged in the list -> the revisions read so far still counts; changed -> read again now
                a.checked_at = old.checked_at if old.fingerprint == a.fingerprint else 0.0
        call(self._set_apps, apps)
        call(self.app._pet_react, "success")
        call(self.fetch_statuses, force)

    def _set_apps(self, apps: list[AppInfo]) -> None:
        self.all_apps, self.by_id = apps, {a.id: a for a in apps}
        self.envs = sorted({a.env for a in apps})
        if self.env_hint and not self.env_choice:
            self.env_choice = next((e for e in self.envs if self.env_hint in e.lower()), "")
            self.env_hint = ""
        self._rebuild()

    def _drain_updates(self) -> None:
        """Apply the status results the worker threads queued, in one go on the UI thread."""
        while self._updates:
            self._app_updated(self._updates.popleft())

    def _app_updated(self, app: AppInfo) -> None:
        self.pending = max(self.pending - 1, 0)
        table = self.query_one("#apps", DataTable)
        if self.problems_only or self.query_text:
            self._dirty = True          # rebuilt at most a few times a second by _flush
        elif app.id in table.rows:
            for key, value in zip(("status", "env", "name", "replicas", "image", "deployed", "detail"),
                                  self._cells(app), strict=False):
                table.update_cell(app.id, key, value)
        self._status_dirty = True

    def _flush(self) -> None:
        self._drain_updates()
        if self._dirty:
            self._dirty = False
            self._rebuild()
        elif self._status_dirty:
            self._update_statusbar()
            self.refresh_chrome()
        self._status_dirty = False

    def _loaded(self, seconds: float = 0.0) -> None:
        self._drain_updates()
        self.pending = 0
        self.last_loaded = datetime.now().strftime("%H:%M:%S")
        # if Azure needed longer than the refresh interval, slow down instead of piling up calls
        if seconds > self.app.refresh_secs and self.app.refresh_secs < 300:
            self.app.refresh_secs = min(int(seconds * 1.5), 300)
            self.app.notify(f"Azure took {seconds:.0f}s for this refresh — refreshing every "
                            f"{self.app.refresh_secs}s from now on. Filter to one environment "
                            f"(1-9) to make it faster.", severity="warning", timeout=12)
        self._update_statusbar()
        self.refresh_chrome()

    # ---- table rendering
    def _visible(self):
        q = self.query_text.lower()
        for a in self.all_apps:
            if self.env_choice and a.env != self.env_choice:
                continue
            if self.problems_only and a.status in OK_STATES:
                continue
            if q and q not in f"{a.name} {a.env} {a.status}".lower():
                continue
            yield a

    @staticmethod
    def _cells(a: AppInfo):
        deployed = PENDING if a.status == PENDING else deployed_text(a.deployed)
        if a.stale:
            detail = Text("last known status; Azure was busy", style="yellow")
        else:
            detail = Text(a.error[:44], style=C_ALERT) if a.error else Text("")
        image = short_image(a.image) + (f" +{a.container_count - 1}" if a.container_count > 1 else "")
        return (Text(a.status, style=STYLE.get(a.status, "")), a.env, a.name,
                PENDING if a.replicas is None else str(a.replicas), image,
                deployed, detail)

    def _rebuild(self) -> None:
        table = self.query_one("#apps", DataTable)
        keep = self._selected_id()
        table.clear()
        for a in self._visible():
            table.add_row(*self._cells(a), key=a.id)
        if keep and keep in table.rows:
            table.move_cursor(row=table.get_row_index(keep))
        scope = self.env_choice or "all"
        if self.problems_only:
            scope += " · problems"
        if self.query_text:
            scope += f" · /{self.query_text}"
        self.set_frame("apps", scope, table.row_count)
        self._update_statusbar()
        self.refresh_chrome()

    def info_rows(self):
        shown = list(self._visible())
        scope = [a for a in self.all_apps if not self.env_choice or a.env == self.env_choice]
        bad = [a for a in scope if a.status not in OK_STATES]
        replicas = sum(a.replicas or 0 for a in scope)
        selected = self.by_id.get(self._selected_id() or "")
        unknown = [a for a in scope if a.status == "UNKNOWN"]
        pending = [a for a in scope if a.status == PENDING]
        return [("Subscription", self.app.context_for(selected), ""),
                ("User", self.app.user_name, ""),
                ("Scope", self.app.context_name, f"bold {C_SCOPE}"),
                ("Environment", self.env_choice or f"all ({len(self.envs)})", f"bold {C_SCOPE}"),
                ("Apps", f"{len(shown)} shown / {len(self.all_apps)} total"
                         + (f"  ·  {len(pending)} not checked" if pending else ""), ""),
                ("Replicas", str(replicas), ""),
                ("Problems", f"{len(bad)}" + (f"  ({len(unknown)} unreadable)" if unknown else ""),
                 f"bold {C_ALERT if bad else C_OK}"),
                self._version_row()]

    def _version_row(self) -> tuple[str, str, str]:
        info = self.app.update_info
        if info:
            return ("Version", f"{VERSION}  ↑ {info.latest} · U", f"bold {C_LABEL}")
        return ("Version", VERSION, "dim")

    def action_upgrade(self) -> None:
        self.app.upgrade()

    def _set_status_message(self, msg: str) -> None:
        self.query_one("#statusbar", Static).update(Text(msg, style="dim"))

    def _update_statusbar(self) -> None:
        scope = [a for a in self.all_apps if not self.env_choice or a.env == self.env_choice]
        counts: dict[str, int] = {}
        for a in scope:
            counts[a.status] = counts.get(a.status, 0) + 1
        bar = Text()
        if self.problems_only:
            bar.append(" problems only ", style=f"bold black on {C_LABEL}")
            bar.append("  ")
        for status in sorted(counts, key=lambda s: SEVERITY.get(s, 9)):
            bar.append(f" {counts[status]} ", style="bold")
            bar.append(status, style=STYLE.get(status, ""))
            bar.append("  ")
        throttled = getattr(self.app.az, "throttled_recently", None)
        if throttled and throttled(120):
            bar.append("  Azure is throttling requests: slowing down ", style="bold yellow")
        if self.pending:
            bar.append(f"  checking revisions… {self.pending} left", style="dim")
        elif self.last_loaded:
            bar.append(f"  updated {self.last_loaded}", style="dim")
        self.query_one("#statusbar", Static).update(bar)
        self.app.alert = any(a.status in ("FAILED", "REV-FAIL", "UNHEALTHY", "STOPPED")
                             for a in self.all_apps)

    def _selected_id(self) -> str | None:
        table = self.query_one("#apps", DataTable)
        if not table.row_count:
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    def _selected(self) -> AppInfo | None:
        app = self.by_id.get(self._selected_id() or "")
        if app is None:
            self.app.notify("No app selected", severity="warning")
        return app

    # ---- actions
    @on(DataTable.RowSelected, "#apps")
    def _open(self, event: DataTable.RowSelected) -> None:
        app = self.by_id.get(event.row_key.value)
        if app:
            self.app.push_screen(AppScreen(app))

    def action_filter(self) -> None:
        self.command_mode = False
        box = self.query_one("#filter", Input)
        box.border_title = "filter"
        box.placeholder = "app, environment or status…   (esc clears)"
        box.display = True
        box.focus()

    @on(Input.Changed, "#filter")
    def _filter_changed(self, event: Input.Changed) -> None:
        if self.command_mode:
            return  # commands only run on enter
        self.query_text = event.value.strip()
        # Rebuilding a large DataTable is expensive; coalesce rapid keystrokes
        # with the existing UI flush tick.
        self._dirty = True

    @on(Input.Submitted, "#filter")
    def _filter_done(self, event: Input.Submitted) -> None:
        if self.command_mode:
            command = event.value
            self.action_clear_filter()
            self._run_command(command)
            return
        self.query_one("#apps", DataTable).focus()

    def action_clear_filter(self) -> None:
        self.command_mode = False
        box = self.query_one("#filter", Input)
        box.value, box.display = "", False
        self.query_text = ""
        self._rebuild()
        self.query_one("#apps", DataTable).focus()

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen())

    def action_context(self) -> None:
        """Choose a subscription without leaving the TUI."""
        selected = self.app.subscription_filter[0] if len(self.app.subscription_filter) == 1 else ""
        self.app.notify("Loading subscriptions…", timeout=5)
        self.app.open_context_picker(selected, self._show_context_picker)

    def _show_context_picker(
        self,
        subscriptions: dict[str, str],
        selected_subscription: str,
    ) -> None:
        self.app.sub_names = subscriptions
        self.app.push_screen(
            ContextScreen(subscriptions, selected_subscription),
            self._context_selected,
        )

    def _context_selected(self, result: tuple[str, str] | None) -> None:
        if result is None:
            return
        subscription = result
        self.app.subscription_filter = [subscription] if subscription else []
        self.sub_ids = None
        self.load()

    def action_login(self) -> None:
        self.app.login()

    def action_logout(self) -> None:
        self.app.logout()

    def action_env_slot(self, slot: int) -> None:
        """k9s-style: 0 = all environments, 1-9 = nth environment."""
        if slot == 0:
            self.env_choice = ""
        elif slot <= len(self.envs):
            self.env_choice = self.envs[slot - 1]
        else:
            return
        self._rebuild()
        self.fetch_statuses()

    def action_command(self) -> None:
        self.command_mode = True
        box = self.query_one("#filter", Input)
        box.border_title = "command"
        box.placeholder = "sub <name> · environment · all · problems · help · quit   (enter to run, esc to cancel)"
        box.value = ""
        box.display = True
        box.focus()

    def _run_command(self, raw: str) -> None:
        cmd = raw.lstrip(":").strip().lower()
        if cmd in ("q", "quit", "exit"):
            self.app.exit()
        elif cmd in ("?", "h", "help"):
            self.action_help()
        elif cmd in ("all", "apps", "*"):
            self.env_choice, self.problems_only = "", False
        elif cmd in ("problems", "bad", "issues"):
            self.problems_only = True
        elif cmd in ("up", "ok"):
            self.problems_only = False
        elif cmd in ("sub", "subscription"):
            self.action_context()
            return
        elif cmd.startswith(("sub ", "subscription ")):
            query = cmd.split(" ", 1)[1].strip()
            match = next((sub_id for sub_id, name in self.app.sub_names.items()
                          if query in sub_id.lower() or query in name.lower()), "")
            if not match:
                self.app.notify(f"No subscription matches '{query}'", severity="warning")
            else:
                self.app.subscription_filter = [match]
                self.sub_ids = None
                self.load()
        elif cmd:
            match = next((e for e in self.envs if cmd in e.lower()), "")
            if not match:
                self.app.notify(f"No environment matches '{cmd}'", severity="warning")
            self.env_choice = match
        self._rebuild()
        self.fetch_statuses()

    def action_cycle_env(self) -> None:
        options = [""] + self.envs
        idx = options.index(self.env_choice) if self.env_choice in options else 0
        self.env_choice = options[(idx + 1) % len(options)]
        self._rebuild()
        self.fetch_statuses()

    def action_problems(self) -> None:
        self.problems_only = not self.problems_only
        self._rebuild()
        if self.problems_only:
            shown = len(list(self._visible()))
            self.app.notify(f"Problems only: {shown} app(s) that are not UP or IDLE"
                            if shown else "Problems only: nothing is broken right now", timeout=5)
        else:
            self.app.notify("Showing all apps", timeout=3)

    def action_reload(self) -> None:
        """r: read every app's revisions now, not only the changed or stale ones."""
        self._last_load = time.monotonic()
        self.load(force=True)

    def action_portal(self) -> None:
        if app := self._selected():
            self.app.open_portal(app)

    def action_url(self) -> None:
        if app := self._selected():
            self.app.open_url(app)

    def action_logs(self) -> None:
        if app := self._selected():
            self.app.first_replica_then(app, "logs")

    def action_shell(self) -> None:
        if app := self._selected():
            self.app.first_replica_then(app, "shell")

    def action_shell_here(self) -> None:
        if app := self._selected():
            self.app.first_replica_then(app, "shell_here")

    def action_describe(self) -> None:
        if app := self._selected():
            self.app.push_screen(DescribeScreen(app))

    def action_why(self) -> None:
        if app := self._selected():
            self.app.push_screen(DiagnoseScreen(app))
