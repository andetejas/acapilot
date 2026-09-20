"""The main list: every container app with its status."""
from __future__ import annotations

import time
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
from ..util import short_image
from .chrome import Crumbs, K9sScreen
from .describe import DescribeScreen
from .detail import AppScreen
from .modals import ContextScreen, HelpScreen


class AppsScreen(K9sScreen):
    AUTO_FOCUS = "#apps"
    CRUMBS = ["apps"]
    HINTS = (("enter", "Open"), ("d", "Describe"), ("l", "Logs"), ("x", "Shell tab"),
             ("/", "Filter"), (":", "Command"), ("g", "Context"), ("e", "Environment"),
             ("p", "Problems"), ("L", "Login"), ("K", "Logout"), ("r", "Refresh"), ("?", "Help"))
    BINDINGS = [
        Binding("l", "logs", "Logs"),
        Binding("d", "describe", "Describe"),
        Binding("x", "shell", "Shell (new tab)"),
        Binding("X", "shell_here", "Shell here", show=False),
        Binding("slash", "filter", "Filter"),
        Binding("e", "cycle_env", "Env"),
        Binding("g", "context", "Context"),
        Binding("L", "login", "Login", show=False),
        Binding("K", "logout", "Logout", show=False),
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
        self.resource_group_choice = ""
        self.env_hint = env_filter.lower()
        self.query_text = ""
        self.problems_only = False
        self.command_mode = False
        self.pending = 0
        self._dirty = False
        self._status_dirty = False
        self.last_loaded = ""
        self.sub_ids: list[str] | None = None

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
                                  ("ACTIVE REVISION", "revision", 34), ("NOTE", "detail", None)):
            table.add_column(label, key=key, width=width)
        table.focus()
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
        self.set_frame("apps", "all", 0)
        self.load()
        self.set_interval(self.app.refresh_secs, self._tick)
        self.set_interval(0.4, self._flush)

    def on_screen_resume(self) -> None:
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)

    def _tick(self) -> None:
        if self.app.screen is self and self.pending == 0:
            self.load()

    # ---- data loading
    def _status_targets(self) -> list[AppInfo]:
        """Apps whose revisions we actually need: the environment on screen."""
        if self.env_choice:
            return [a for a in self.all_apps if a.env == self.env_choice
                    and (not self.resource_group_choice or a.rg == self.resource_group_choice)]
        return [a for a in self.all_apps
                if not self.resource_group_choice or a.rg == self.resource_group_choice]

    @work(thread=True, exclusive=True, group="status", exit_on_error=False)
    def fetch_statuses(self, refresh_all: bool = False) -> None:
        az, call = self.app.az, self.app.call_from_thread
        targets = [a for a in self._status_targets() if refresh_all or a.status == PENDING]
        if not targets:
            call(self._loaded, 0.0)
            return
        call(self._set_pending, len(targets))

        def fetch(app: AppInfo) -> None:
            try:
                app.apply_revisions(az.revisions(app.id))
            except Exception as exc:
                app.status, app.error = "UNKNOWN", str(exc)
            call(self._app_updated, app)

        started = time.time()
        with ThreadPoolExecutor(max_workers=self.app.parallel) as pool:
            list(pool.map(fetch, targets))
        call(self._loaded, time.time() - started)

    def _set_pending(self, count: int) -> None:
        self.pending = count
        self._update_statusbar()

    @work(thread=True, exclusive=True, group="apps", exit_on_error=False)
    def load(self) -> None:
        az = self.app.az
        call = self.app.call_from_thread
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
            call(self.app.notify, f"Could not list apps: {exc}", severity="error", timeout=15)
            call(self._set_status_message, f"error: {exc}")
            return

        previous = self.by_id
        apps = sorted((AppInfo.from_graph(r) for r in rows), key=lambda a: (a.env, a.name))
        for a in apps:  # keep last known status while refreshing, avoids flicker
            if a.id in previous:
                old = previous[a.id]
                a.status, a.replicas, a.revisions, a.error = old.status, old.replicas, old.revisions, old.error
        call(self._set_apps, apps)
        call(self.fetch_statuses, True)

    def _set_apps(self, apps: list[AppInfo]) -> None:
        self.all_apps, self.by_id = apps, {a.id: a for a in apps}
        self.envs = sorted({a.env for a in apps})
        if self.env_hint and not self.env_choice:
            self.env_choice = next((e for e in self.envs if self.env_hint in e.lower()), "")
            self.env_hint = ""
        self._rebuild()

    def _app_updated(self, app: AppInfo) -> None:
        self.pending = max(self.pending - 1, 0)
        table = self.query_one("#apps", DataTable)
        if self.problems_only or self.query_text:
            self._dirty = True          # rebuilt at most a few times a second by _flush
        elif app.id in table.rows:
            for key, value in zip(("status", "env", "name", "replicas", "image", "revision", "detail"),
                                  self._cells(app), strict=False):
                table.update_cell(app.id, key, value)
        self._status_dirty = True

    def _flush(self) -> None:
        if self._dirty:
            self._dirty = False
            self._rebuild()
        elif self._status_dirty:
            self._update_statusbar()
            self.refresh_chrome()
        self._status_dirty = False

    def _loaded(self, seconds: float = 0.0) -> None:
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
            if self.resource_group_choice and a.rg != self.resource_group_choice:
                continue
            if self.problems_only and a.status in OK_STATES:
                continue
            if q and q not in f"{a.name} {a.env} {a.status}".lower():
                continue
            yield a

    @staticmethod
    def _cells(a: AppInfo):
        revs = ", ".join(r["name"] for r in a.active) or "-"
        detail = Text(a.error[:44], style=C_ALERT) if a.error else Text("")
        image = short_image(a.image) + (f" +{a.container_count - 1}" if a.container_count > 1 else "")
        return (Text(a.status, style=STYLE.get(a.status, "")), a.env, a.name,
                PENDING if a.replicas is None else str(a.replicas), image,
                revs if len(revs) <= 45 else revs[:44] + "…", detail)

    def _rebuild(self) -> None:
        table = self.query_one("#apps", DataTable)
        keep = self._selected_id()
        table.clear()
        for a in self._visible():
            table.add_row(*self._cells(a), key=a.id)
        if keep and keep in table.rows:
            table.move_cursor(row=table.get_row_index(keep))
        scope = self.env_choice or "all"
        if self.resource_group_choice:
            scope += f" · rg:{self.resource_group_choice}"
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
        if self.resource_group_choice:
            scope = [a for a in scope if a.rg == self.resource_group_choice]
        bad = [a for a in scope if a.status not in OK_STATES]
        replicas = sum(a.replicas or 0 for a in scope)
        selected = self.by_id.get(self._selected_id() or "")
        unknown = [a for a in scope if a.status == "UNKNOWN"]
        pending = [a for a in scope if a.status == PENDING]
        calls = getattr(self.app.az, "calls", 0)
        throttled = getattr(self.app.az, "throttled", 0)
        api = f"{calls} calls" + (f"  ·  {throttled} throttled" if throttled else "")
        return [("Context", self.app.context_for(selected), ""),
                ("User", self.app.user_name, ""),
                ("Subscription", self.app.context_name, f"bold {C_SCOPE}"),
                ("Resource group", self.resource_group_choice or f"all ({len({a.rg for a in scope})})", ""),
                ("Environment", self.env_choice or f"all ({len(self.envs)})", f"bold {C_SCOPE}"),
                ("Apps", f"{len(shown)} shown / {len(self.all_apps)} total"
                         + (f"  ·  {len(pending)} not checked" if pending else ""), ""),
                ("Replicas", str(replicas), ""),
                ("Problems", f"{len(bad)}" + (f"  ({len(unknown)} unreadable)" if unknown else ""),
                 f"bold {C_ALERT if bad else C_OK}"),
                ("Azure API", api if calls else "-", f"bold {C_ALERT}" if throttled else "dim"),
                ("Refresh", f"{self.app.refresh_secs}s · {self.last_loaded or 'loading…'} · {VERSION}", "dim")]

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
        """Choose subscription and resource-group scope without leaving the TUI."""
        selected = self.app.subscription_filter[0] if len(self.app.subscription_filter) == 1 else ""
        self.app.notify("Loading subscriptions and resource groups…", timeout=5)
        self.app.open_context_picker(selected, self.resource_group_choice, self._show_context_picker)

    def _show_context_picker(
        self,
        subscriptions: dict[str, str],
        resource_groups: dict[str, list[str]],
        selected_subscription: str,
        selected_resource_group: str,
    ) -> None:
        self.app.sub_names = subscriptions
        self.app.push_screen(
            ContextScreen(subscriptions, resource_groups, selected_subscription, selected_resource_group),
            self._context_selected,
        )

    def _context_selected(self, result: tuple[str, str] | None) -> None:
        if result is None:
            return
        subscription, resource_group = result
        if subscription and resource_group and not any(
            a.sub == subscription and a.rg == resource_group for a in self.all_apps
        ):
            resource_group = ""
            self.app.notify("That resource group is not in the selected subscription; showing all groups.",
                            severity="warning", timeout=6)
        self.app.subscription_filter = [subscription] if subscription else []
        self.resource_group_choice = resource_group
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
        box.placeholder = "environment name · all · problems · help · quit   (enter to run, esc to cancel)"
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
        self.load()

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
