"""The main list: every container app with its status."""
from __future__ import annotations

import time
import zlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal
from textual.widgets import DataTable, Input, Static

from .. import __version__ as VERSION
from .. import insights, inventory_cache, viewstate
from ..azure import AuthExpiredError, AzureError, CliMissingError, graph_resilient
from ..branding import C_ALERT, C_KEY, C_LABEL, C_OK, C_PANEL, C_SCOPE, C_WARN
from ..constants import APPS_QUERY, APPS_QUERY_BASIC, OK_STATES, PENDING, SEVERITY, STYLE, SYMBOL, status_label
from ..diagnose import CRITICAL, WARNING, analyze
from ..models import AppInfo
from ..util import _p, clip, deployed_text, deployment_badges, image_tag, now_ist, rev_suffix, short_image
from .chrome import CommandSuggester, K9sScreen
from .columns import visible_columns
from .commands import APP_VERBS, match_apps, parse
from .compare import start_compare
from .describe import DescribeScreen
from .detail import AppScreen
from .diagnose import DiagnoseScreen
from .freshness import ago, spinner
from .insights import InsightsScreen
from .modals import ConfirmScreen, ContextScreen, FilterScreen, HelpScreen
from .restart import (
    POWER_STATES,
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

# (header, key, width). ENVIRONMENT is left out while one environment is selected: every row would repeat it.
COLUMNS = (("STATUS", "status", 13), ("ENVIRONMENT", "env", 24), ("APP", "name", 30), ("REPLICAS", "replicas", 8),
           ("TAG", "image", 24), ("DEPLOYED", "deployed", 22), ("BY", "deployer", 5), ("NOTE", "detail", None))
PROBLEMS = "problems"


class AppsScreen(K9sScreen):
    AUTO_FOCUS = "#apps"
    CRUMBS = ["apps"]
    HINTS = (("enter", "Open"), ("w", "Why?"), ("l", "Logs"), ("m", "Metrics"), ("/", "Search"), ("f", "Filters"))
    HELP_SECTION = "Apps list"
    BINDINGS = [
        Binding("l", "logs", "Logs"),
        Binding("d", "describe", "Describe"),
        Binding("R", "restart", "Restart"),
        Binding("T", "toggle_power", "Start/Stop app", show=False),
        Binding("w", "why", "Why failing?"),
        Binding("c", "compare", "Compare envs"),
        Binding("m", "metrics", "Metrics & changes"),
        Binding("x", "shell", "Shell (new tab)"),
        Binding("X", "shell_here", "Shell here", show=False),
        Binding("slash", "filter", "Search"),
        Binding("f", "filters", "Filters"),
        Binding("F", "clear_filters", "Clear filters", show=False),
        Binding("v", "toggle_preview", "Preview"),
        Binding("e", "cycle_env", "Env"),
        Binding("g", "context", "Subscriptions"),
        Binding("L", "login", "Login", show=False),
        Binding("K", "logout", "Logout", show=False),
        Binding("U", "upgrade", "Upgrade", show=False),
        Binding("p", "problems", "Problems"),
        Binding("o", "portal", "Portal"),
        Binding("u", "url", "URL"),
        Binding("s", "cycle_sort", "Sort"),
        Binding("S", "reverse_sort", "Reverse sort", show=False),
        Binding("escape", "clear_filter", "Clear", show=False),
        Binding("colon", "command", "Command", show=False),
        Binding("tab", "complete_command", "Complete", show=False, priority=True),
        Binding("question_mark", "help", "Help", show=False),
        Binding("n", "notifications", "Notifications", show=False),
        Binding("q", "app.quit", "Quit"),
        *[Binding(str(i), f"env_slot({i})", "", show=False) for i in range(10)],
    ]

    _loaded_at = 0.0         # time.monotonic() of the last finished refresh, for "updated 12s ago"
    _spin = 0                # spinner frame, advanced by the footer's 1 s tick
    _resize_timer = None     # debounce for the width-dependent columns
    _detail_width: int | None = None

    def __init__(self, env_filter: str = "") -> None:
        super().__init__()
        self.all_apps: list[AppInfo] = []
        self.by_id: dict[str, AppInfo] = {}
        self.envs: list[str] = []
        self.env_choice = ""
        self.env_hint = env_filter.lower()
        self.query_text = ""
        self.status_filter = ""     # "" all, "problems", or one status such as "FAILED"
        self.type_filter = ""       # environment type: Express, Workload profiles, Consumption only
        self.region_filter = ""     # Azure location, for example westeurope
        self.show_preview = True
        self._columns: tuple[str, ...] = ()
        self._graph_query = APPS_QUERY
        self.command_mode = False
        self.pending = 0
        self._dirty = False
        self._status_dirty = False
        self.last_loaded = ""
        self.sub_ids: list[str] | None = None
        self._updates: deque[AppInfo] = deque()   # filled by worker threads, drained on the UI thread
        self._last_load = 0.0
        self.sort_column: str | None = None
        self.sort_reverse = False
        self._cache_identity = "-"
        self._cache_saved_at = 0.0
        self._cache_dirty = False
        self._rendered_cells: dict[str, dict] = {}
        self._insights: dict[str, tuple[float, dict]] = {}   # app id -> (when read, metrics), preview only
        self._deployer_tried: set[str] = set()
        self.failed_subs: dict[str, str] = {}   # subscription id -> why it could not be listed this time
        self._busy_since = 0.0                  # when the running refresh started (0 when idle), for the watchdog
        self._generation = 0                    # bumped by the watchdog so a stuck refresh cannot apply old results

    @property
    def problems_only(self) -> bool:
        return self.status_filter == PROBLEMS

    @problems_only.setter
    def problems_only(self, value: bool) -> None:
        self.status_filter = PROBLEMS if value else ""

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        with Horizontal(id="filterbar"):
            yield Input(placeholder="search apps…  (/)", id="filter")
            yield Static(id="pills")
        with Container(id="frame"):
            yield DataTable(id="apps", cursor_type="row")
            yield Static(id="preview")
        yield Static("", id="statusbar")
        yield from self.footer()

    def on_mount(self) -> None:
        self._view_start()
        table = self.query_one("#apps", DataTable)
        self._ensure_columns()
        table.focus()
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
        self.set_frame("apps", "all", 0)
        self._last_load = time.monotonic()
        self.load()
        self.set_interval(2.0, self._tick)   # checks the (adaptive) refresh interval, see _loaded
        self.set_interval(0.4, self._flush)
        self.set_interval(self.DEPLOYER_EVERY, self._fill_deployers)

    def on_screen_resume(self) -> None:
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
        self._rebuild()
        for app in self.all_apps:
            if app.restart_state == "restarting":
                self._watch_restart(app)
            elif app.restart_state in POWER_STATES:
                self._watch_power(app, "start" if app.restart_state == "starting" else "stop")

    WATCHDOG_SECONDS = 180  # a refresh that takes longer than this is abandoned and started again

    def _tick(self) -> None:
        if self._busy_since and time.monotonic() - self._busy_since > self.WATCHDOG_SECONDS:
            self._restart_stuck_refresh()
            return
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
    def fetch_statuses(self, refresh_all: bool = False, generation: int | None = None) -> None:
        az, call = self.app.az, self.app.call_from_thread
        generation = self._generation if generation is None else generation
        must, optional = self._plan_status_reads(refresh_all)
        throttled = getattr(az, "throttled_recently", lambda *a: False)
        if optional and (throttled(60) or self.app.auth_expired):
            optional = []  # Azure is refusing calls: keep the last known status and read it later
        targets = must + optional
        if not targets:
            self._save_inventory_cache()
            call(self._loaded, 0.0)
            return
        call(self._set_pending, len(targets))
        optional_ids = {a.id for a in optional}

        def fetch(app: AppInfo) -> None:
            if app.id in optional_ids and throttled(15):
                self._updates.append(app)   # skipped this round; counts as done for the progress bar
                return
            before = (app.status, app.replicas, app.deployed)
            try:
                app.apply_revisions(az.revisions(app.id))
                app.checked_at, app.stale = time.monotonic(), False
            except Exception as exc:
                if isinstance(exc, (AuthExpiredError, CliMissingError)) and not self.app.auth_expired:
                    call(self.app.report_azure_error, exc)
                if app.status in (PENDING, "UNKNOWN"):
                    app.status, app.error = "UNKNOWN", str(exc)
                else:  # keep the last known status, marked as older, instead of flipping to UNKNOWN
                    app.stale, app.error = True, str(exc)
                app.checked_at = time.monotonic()
            if before != (app.status, app.replicas, app.deployed):
                self._cache_dirty = True
            self._updates.append(app)

        started = time.time()
        with ThreadPoolExecutor(max_workers=self.app.parallel) as pool:
            list(pool.map(fetch, targets))
        if generation != self._generation:
            return  # the watchdog gave up on this refresh and started a new one
        self._save_inventory_cache()
        call(self._loaded, time.time() - started)

    def _save_inventory_cache(self) -> None:
        if not self._cache_dirty:
            return
        try:
            self._cache_dirty = not inventory_cache.save(
                self._cache_identity, self.app.subscription_filter, self.sub_ids or [], self.all_apps)
        except OSError:
            pass

    def _set_pending(self, count: int) -> None:
        self.pending = count
        self._update_statusbar()

    @work(thread=True, exclusive=True, group="apps", exit_on_error=False)
    def load(self, force: bool = False) -> None:
        az = self.app.az
        call = self.app.call_from_thread
        generation = self._generation
        self._busy_since = time.monotonic()
        call(self.app._pet_react, "working", 60.0)
        call(self._set_status_message, self._first_load_text() or "refreshing from Azure...")
        try:
            if not self.app.mock:
                identity_key = getattr(az, "identity_key", lambda: "-")()
                self._cache_identity = identity_key
                cached = inventory_cache.load(identity_key, self.app.subscription_filter) if not self.all_apps else None
                if cached:
                    cached_apps = []
                    for item in cached["apps"]:
                        graph_row = {target: item.get(source) for target, source in (
                            ("id", "id"), ("name", "name"), ("env", "env"), ("resourceGroup", "rg"),
                            ("subscriptionId", "sub"), ("location", "location"), ("prov", "prov"),
                            ("running", "running"), ("latest", "latest"), ("ready", "ready"),
                            ("fqdn", "fqdn"), ("eventStream", "event_stream"), ("image", "image"),
                            ("envType", "env_type"), ("containerCount", "container_count"),
                            ("deployedBy", "deployed_by"))}
                        app = AppInfo.from_graph(graph_row)
                        app.deployed_by = insights.translate_deployer(app.deployed_by, self._pipelines())
                        app.status = item.get("status", PENDING)
                        app.replicas = item.get("replicas")
                        app.cached_deployed = item.get("deployed", "")
                        app.stale = True
                        cached_apps.append(app)
                    self.sub_ids = cached.get("subscription_ids") or None
                    self._cache_identity = identity_key
                    self._cache_saved_at = cached.get("saved_at", 0.0)
                    call(self._set_cached_apps, cached_apps, cached.get("saved_at", 0.0))
            if self.sub_ids is None:
                subs = az.subscriptions()
                wanted = [s.lower() for s in self.app.subscription_filter]
                self.sub_ids = [s["subscriptionId"] for s in subs if not wanted
                                or s["subscriptionId"].lower() in wanted
                                or s.get("displayName", "").lower() in wanted]
            try:
                rows, failed = graph_resilient(az, self._graph_query, self.sub_ids) if self.sub_ids else ([], {})
            except (AuthExpiredError, CliMissingError):
                raise
            except AzureError as exc:
                if self._graph_query == APPS_QUERY_BASIC or "429" in str(exc) or "Network" in str(exc):
                    raise
                # Azure rejected the environment-type join: fall back to the plain list for this session.
                self._graph_query = APPS_QUERY_BASIC
                rows, failed = graph_resilient(az, self._graph_query, self.sub_ids)
        except Exception as exc:
            self._busy_since = 0.0
            if generation != self._generation:
                return
            call(self.app._pet_react, "error", 5.0)
            if isinstance(exc, (AuthExpiredError, CliMissingError)):
                call(self.app.report_azure_error, exc)
                call(self._update_statusbar)   # shows the sign-in banner next to the last known data
            else:
                call(self.app.notify, f"Could not list apps: {exc}", severity="error", timeout=15)
                call(self._set_status_message, f"error: {exc}")
            return
        if generation != self._generation:
            return  # the watchdog gave up on this refresh and started a new one
        call(self._note_failed_subs, failed)

        previous = self.by_id
        apps = sorted((AppInfo.from_graph(r) for r in rows), key=lambda a: (a.env, a.name))
        names = self._pipelines()
        if names:
            for a in apps:
                a.deployed_by = insights.translate_deployer(a.deployed_by, names)
        fields = inventory_cache.FIELDS
        if len(apps) != len(previous) or any(
                app.id not in previous or any(getattr(app, field) != getattr(previous[app.id], field)
                                               for field in fields)
                for app in apps):
            self._cache_dirty = True
        for a in apps:  # keep last known status while refreshing, avoids flicker
            if a.id in previous:
                old = previous[a.id]
                a.status, a.replicas, a.revisions, a.error = old.status, old.replicas, old.revisions, old.error
                a.stale = old.stale
                a.cached_deployed = old.cached_deployed
                if not a.deployed_by and old.deployed_by:   # no tag: keep what the activity log or cache said
                    a.deployed_by, a.deployed_by_source = old.deployed_by, old.deployed_by_source
                a.restart_state, a.restart_revision = old.restart_state, old.restart_revision
                a.restart_message, a.restart_started_at = old.restart_message, old.restart_started_at
                a.restart_deadline, a.restart_before = old.restart_deadline, old.restart_before
                a.restart_before_restarts = old.restart_before_restarts
                # unchanged in the list -> the revisions read so far still counts; changed -> read again now
                a.checked_at = old.checked_at if old.fingerprint == a.fingerprint else 0.0
        call(self._set_apps, apps)
        call(self.app._pet_react, "success")
        call(self.fetch_statuses, force, generation)

    def _set_apps(self, apps: list[AppInfo]) -> None:
        self.all_apps, self.by_id = apps, {a.id: a for a in apps}
        self.envs = sorted({a.env for a in apps})
        if self.env_hint and not self.env_choice:
            self.env_choice = next((e for e in self.envs if self.env_hint in e.lower()), "")
            self.env_hint = ""
        self._sync_table()
        self._refresh_list_chrome()
        self._view_apps_loaded()

    def _set_cached_apps(self, apps: list[AppInfo], saved_at: float) -> None:
        self._from_cache = True
        try:
            self._set_apps(apps)
        finally:
            self._from_cache = False
        age_seconds = max(0, int(time.time() - saved_at))
        self._set_status_message(f"showing saved app list from {age_seconds // 60}m ago · refreshing from Azure…")

    def _drain_updates(self) -> None:
        """Apply the status results the worker threads queued, in one go on the UI thread."""
        while self._updates:
            self._app_updated(self._updates.popleft())

    def _app_updated(self, app: AppInfo) -> None:
        self.pending = max(self.pending - 1, 0)
        self._dirty = True
        self._status_dirty = True

    def _flush(self) -> None:
        self._drain_updates()
        if self._dirty:
            self._dirty = False
            self._sync_table()
            self._refresh_list_chrome()
        elif self._status_dirty:
            self._update_statusbar()
            self.refresh_chrome()
        self._status_dirty = False

    def _note_failed_subs(self, failed: dict[str, str]) -> None:
        """Say once which subscriptions could not be listed; the apps of the others are shown anyway."""
        if failed and set(failed) != set(self.failed_subs):
            names = ", ".join(self.app.sub_names.get(sub, sub) for sub in failed)
            reason = next(iter(failed.values()))[:160]
            self.app.notify(f"Could not list apps in {len(failed)} subscription{'s' if len(failed) != 1 else ''}: "
                            f"{names}.\nShowing the others. Reason: {reason}", title="Some apps are missing",
                            severity="warning", timeout=15)
        self.failed_subs = dict(failed)

    def _restart_stuck_refresh(self) -> None:
        """Watchdog: Azure has not answered for WATCHDOG_SECONDS. Drop that refresh and start a new one."""
        self._generation += 1
        self._busy_since = 0.0
        self.pending = 0
        self._updates.clear()
        for group in ("apps", "status"):
            self.workers.cancel_group(self, group)
        self.app.notify(f"Azure did not answer for {self.WATCHDOG_SECONDS // 60} minutes; trying again. "
                        "The list shows the last known data meanwhile.", severity="warning", timeout=10)
        self._last_load = time.monotonic()
        self.load()

    def _loaded(self, seconds: float = 0.0) -> None:
        self._busy_since = 0.0
        self._loaded_at = time.monotonic()
        self._drain_updates()
        self.pending = 0
        self.last_loaded = now_ist().strftime("%H:%M:%S IST")
        if not any(a.stale for a in self.all_apps):
            self._cache_saved_at = 0.0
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
            if self.status_filter == PROBLEMS and (a.status in OK_STATES or a.status == "DEPLOYING"):
                continue
            if self.status_filter not in ("", PROBLEMS) and a.status != self.status_filter:
                continue
            if self.type_filter and (a.env_type or "Unknown") != self.type_filter:
                continue
            if self.region_filter and a.location != self.region_filter:
                continue
            if q and q not in f"{a.name} {a.env} {a.status} {a.image} {a.location}".lower():
                continue
            yield a

    def _refresh_list_chrome(self) -> None:
        scope = self.env_choice or "all"
        if self.query_text:
            scope += f" · /{self.query_text}"
        table = self.query_one("#apps", DataTable)
        self.set_frame("apps", scope, table.row_count)
        self._update_pills()
        self._update_preview()
        self._update_statusbar()
        self.refresh_chrome()

    @staticmethod
    def _cells(a: AppInfo, deployer: str = "-") -> dict:
        deployed = PENDING if a.status == PENDING else deployed_text(a.deployed)
        if a.restart_state:
            note = a.restart_message or a.restart_state
            color = {"restarting": "yellow", "stopping": "yellow", "starting": "yellow", "restarted": "green",
                     "stopped": "green", "started": "green", "failed": "red"}.get(a.restart_state, "dim")
            detail = Text(note, style=color)
        elif a.stale:
            note = "cached status; refreshing" if not a.revisions else "last known status; Azure was busy"
            detail = Text(note, style="yellow")
        else:
            detail = Text(a.error[:44], style=C_ALERT) if a.error else Text("")
        tag = image_tag(a.image, a.name) + (f" +{a.container_count - 1}" if a.container_count > 1 else "")
        return {"status": Text(status_label(a.status), style=STYLE.get(a.status, "")), "env": a.env,
                "name": a.name, "replicas": PENDING if a.replicas is None else str(a.replicas),
                "image": tag, "deployed": deployed, "deployer": deployer, "detail": detail}

    def _screen_width(self) -> int:
        return self.size.width or self.app.size.width or 160

    def _detail_room(self, wanted: tuple[str, ...]) -> int | None:
        """Width for NOTE: whatever the other visible columns leave free (None: size to the content)."""
        width = self._screen_width()
        fixed = sum((w or 0) + 2 for _, key, w in COLUMNS if key in wanted and key != "detail")
        room = width - fixed - 2 - 2 - 2   # cell padding of NOTE, frame border, scroll bar
        return max(12, room) if "detail" in wanted and room > 0 else None

    def _ensure_columns(self) -> bool:
        """Columns by terminal width (see columns.visible_columns); ENVIRONMENT is hidden while one environment is
        selected. NOTE takes the freed space. True when the columns changed."""
        override = getattr(getattr(self.app, "config", None), "columns", None)
        wanted = visible_columns(self._screen_width(), bool(self.env_choice), override or None)
        detail = self._detail_room(wanted)
        if wanted == self._columns and detail == self._detail_width:
            return False
        if self.sort_column and self.sort_column not in wanted:
            self.sort_column = None
        table = self.query_one("#apps", DataTable)
        table.clear(columns=True)
        for label, key, width in COLUMNS:
            if key in wanted:
                table.add_column(label, key=key, width=detail if key == "detail" else width)
        self._columns, self._detail_width = wanted, detail
        return True

    def on_resize(self) -> None:
        """Debounced: a drag fires many resize events; the columns are rebuilt once, 150 ms after the last."""
        if self._resize_timer is not None:
            self._resize_timer.stop()
        self._resize_timer = self.set_timer(0.15, self._after_resize)

    def _after_resize(self) -> None:
        self._resize_timer = None
        before = (self._columns, self._detail_width)
        self._sync_table()
        if before != (self._columns, self._detail_width):
            self._refresh_list_chrome()

    def _sort_value(self, column: str, value):
        text = str(value).strip()
        if column == "status":
            return SEVERITY.get(text.split()[-1] if text else "", 99)
        if column == "replicas":
            try:
                return int(text)
            except ValueError:
                return 10**9
        if column == "deployed":
            unit = text.split()[0] if text and text != "-" else ""
            try:
                amount, suffix = int(unit[:-1]), unit[-1]
                return amount * {"s": 1, "m": 60, "h": 3600, "d": 86400}[suffix]
            except (ValueError, KeyError, IndexError):
                return 10**18
        return text.casefold()

    def _sort_table(self, table: DataTable) -> None:
        selected = self._selected_id()
        if self.sort_column:
            column = self.sort_column
            table.sort(column, key=lambda value: self._sort_value(column, value), reverse=self.sort_reverse)
        elif "env" in self._columns:
            table.sort("env", "name")
        else:
            table.sort("name")
        if selected and selected in table.rows:
            table.move_cursor(row=table.get_row_index(selected))

    def _sync_table(self) -> None:
        """Reconcile visible rows by key instead of clearing the table on every refresh."""
        table = self.query_one("#apps", DataTable)
        selected = self._selected_id()
        old_cursor = table.cursor_row
        columns_changed = self._ensure_columns()
        visible = {app.id: app for app in self._visible()}
        needs_sort = columns_changed
        if columns_changed:
            table.clear()
            self._rendered_cells.clear()
        else:
            for row_key in list(table.rows):
                if row_key.value not in visible:
                    table.remove_row(row_key)
                    self._rendered_cells.pop(row_key.value, None)
        badges = deployment_badges([app.deployed_by for app in visible.values()])
        for app in visible.values():
            cells = self._cells(app, badges.get(app.deployed_by, "-"))
            if app.id in table.rows:
                for key in self._columns:
                    if cells[key] != self._rendered_cells.get(app.id, {}).get(key):
                        table.update_cell(app.id, key, cells[key])
                        if key == self.sort_column:
                            needs_sort = True
            else:
                table.add_row(*(cells[key] for key in self._columns), key=app.id)
                needs_sort = True
            self._rendered_cells[app.id] = cells
        if needs_sort:
            self._sort_table(table)
        if (not selected or selected not in table.rows) and table.row_count:
            table.move_cursor(row=min(old_cursor, table.row_count - 1))

    @on(DataTable.HeaderSelected, "#apps")
    def _header_selected(self, event: DataTable.HeaderSelected) -> None:
        column = str(event.column_key.value)
        if self.sort_column == column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column, self.sort_reverse = column, False
        self._sort_table(self.query_one("#apps", DataTable))
        self._refresh_list_chrome()

    def _rebuild(self) -> None:
        self._sync_table()
        self._refresh_list_chrome()

    # ---- filter bar and preview
    def _filter_label(self, key: str) -> str:
        value = {"status": self.status_filter, "env_type": self.type_filter, "region": self.region_filter}[key]
        if key == "status" and value == PROBLEMS:
            return "Problems"
        return value or "All"

    def _update_pills(self) -> None:
        t = Text()
        for key, label in (("status", "Status"), ("env_type", "Type"), ("region", "Region")):
            value = self._filter_label(key)
            active = value != "All"
            t.append(f" {label}: {value} ▾ ", style=f"bold black on {C_LABEL}" if active else f"{C_KEY} on {C_PANEL}")
            t.append(" ")
        t.append(" f filters", style="dim")
        if self.status_filter or self.type_filter or self.region_filter or self.query_text:
            t.append(" · F clear all", style="dim")
        try:
            self.query_one("#pills", Static).update(t)
        except Exception:
            pass

    def _update_preview(self) -> None:
        """Quick facts for the selected app below the table, without leaving the list."""
        try:
            box = self.query_one("#preview", Static)
        except Exception:
            return
        box.display = self.show_preview and not self.has_class("-zoom")
        app = self.by_id.get(self._selected_id() or "")
        waiting = self._first_load_text()
        if waiting:
            box.display = True
            box.update(Text(waiting, style="dim"))
            return
        if not self.show_preview or app is None:
            box.update("")
            return
        t = Text()
        t.append(f"{status_label(app.status)} ", style=STYLE.get(app.status, ""))
        t.append(app.name, style="bold")
        t.append(f"  ·  {app.env}", style=C_SCOPE)
        if app.env_type:
            t.append(f" ({app.env_type})", style="dim")
        t.append(f"  ·  {app.location or '-'}", style="dim")
        if app.fqdn:
            t.append(f"  ·  https://{app.fqdn}", style=C_KEY)
        t.append("\n")
        t.append("Revisions   ", style=C_LABEL)
        active = sorted(app.active, key=lambda r: -(_p(r, "trafficWeight") or 0))
        if app.stale and not app.revisions:
            t.append("cached status; waiting for live revision data", style="yellow")
        elif active:
            parts = []
            for r in active[:4]:
                health = _p(r, "healthState") or "-"
                parts.append(f"{rev_suffix(r['name'], app.name)} {_p(r, 'trafficWeight') or 0}% traffic, "
                             f"{_p(r, 'replicas') or 0} replica(s), {health}")
            t.append(" · ".join(parts))
        else:
            t.append("not read yet" if app.status == PENDING else "no active revision", style="dim")
        if app.latest and app.ready and app.latest != app.ready:
            t.append(f"   newest {rev_suffix(app.latest, app.name)} never became ready", style=f"bold {C_ALERT}")
        t.append("\n")
        t.append("Deployed    ", style=C_LABEL)
        t.append(deployed_text(app.deployed) if app.deployed else "-")
        if app.deployed_by:
            t.append(f" by {clip(app.deployed_by, 48)}")
            if app.deployed_by_source:
                t.append(f" ({app.deployed_by_source})", style="dim")
        t.append(f"  ·  image {clip(short_image(app.image), 60)}", style="dim")
        if app.checked_at:
            t.append(f"  ·  checked {int(time.monotonic() - app.checked_at)}s ago", style="dim")
        t.append("\n")
        t.append("Why         ", style=C_LABEL)
        if app.status in OK_STATES or app.status == PENDING:
            waiting = app.status == PENDING
            t.append("…" if waiting else "● no problems found", style="dim" if waiting else C_OK)
        else:
            top = next((f for f in analyze(app, {}, app.revisions, {}) if f.severity in (CRITICAL, WARNING)), None)
            t.append("<w> ", style=f"bold {C_KEY}")
            if top:
                t.append(top.title, style=f"bold {C_ALERT if top.severity == CRITICAL else C_LABEL}")
                detail = top.detail or (top.evidence[0] if top.evidence else "")
                room = max(20, (box.size.width or 160) - t.cell_len % max(box.size.width or 160, 1) - 6)
                if detail:
                    t.append(f" — {clip(detail, room)}", style="dim")
            else:
                t.append(f"status {app.status}", style=STYLE.get(app.status, ""))
        cached = self._insights.get(app.id)
        if cached and cached[1]:
            t.append("\n")
            t.append("Last hour   ", style=C_LABEL)
            for i, (label, chart, value) in enumerate(insights.summary_line(cached[1])):
                t.append(("  ·  " if i else "") + f"{label} ", style="dim")
                t.append(chart, style=C_OK)
                t.append(f" {value}")
            t.append("   <m> more", style=f"bold {C_KEY}")
        box.update(t)

    @on(DataTable.RowHighlighted, "#apps")
    def _highlighted(self, event: DataTable.RowHighlighted) -> None:
        self._update_preview()
        self._schedule_insights()

    # ---- metrics for the preview, and who deployed (activity log) --------------------------------------------
    INSIGHTS_DELAY = 1.2     # seconds the cursor must rest on an app before its metrics are read
    INSIGHTS_MAX_AGE = 60    # seconds a preview's metrics are reused
    DEPLOYER_EVERY = 4.0     # one activity-log read every few seconds for apps without a deployedBy tag

    def _schedule_insights(self) -> None:
        timer = getattr(self, "_insights_timer", None)
        if timer is not None:
            timer.stop()
        self._insights_timer = self.set_timer(self.INSIGHTS_DELAY, self._insights_for_selected)

    def _insights_for_selected(self) -> None:
        app = self._selected()
        if app is None or not self.show_preview or self.app.screen is not self or self.app.auth_expired:
            return
        cached = self._insights.get(app.id)
        if cached and time.monotonic() - cached[0] < self.INSIGHTS_MAX_AGE:
            return
        self.fetch_insights(app)

    @work(thread=True, exclusive=True, group="insights", exit_on_error=False)
    def fetch_insights(self, app: AppInfo) -> None:
        throttled = getattr(self.app.az, "throttled_recently", lambda *a: False)
        if throttled(60):
            return  # metrics are a nice-to-have: never add load while Azure is throttling
        try:
            series = insights.parse_metrics(self.app.az.metrics(app.id, "1h"))
        except Exception:
            series = {}
        self.app.call_from_thread(self._insights_ready, app.id, series)

    def _insights_ready(self, app_id: str, series: dict) -> None:
        self._insights[app_id] = (time.monotonic(), series)
        if app_id == self._selected_id():
            self._update_preview()

    def _fill_deployers(self) -> None:
        """BY for apps without a deployedBy tag: read the activity log of one visible app at a time."""
        if self.app.screen is not self or self.app.auth_expired or self.pending:
            return
        throttled = getattr(self.app.az, "throttled_recently", lambda *a: False)
        if throttled(120):
            return
        app = next((a for a in self._visible() if not a.deployed_by and a.id not in self._deployer_tried), None)
        if app is not None:
            self._deployer_tried.add(app.id)
            self.fetch_deployer(app)

    def _pipelines(self) -> dict:
        """The [pipelines] name map from config.toml ({} when absent or not a table)."""
        names = getattr(getattr(self.app, "config", None), "pipelines", None)
        return names if isinstance(names, dict) else {}

    @work(thread=True, group="deployers", exit_on_error=False)
    def fetch_deployer(self, app: AppInfo) -> None:
        try:
            who = insights.last_deployer(insights.parse_activity(self.app.az.activity(app.id), self._pipelines()))
        except Exception:
            return  # no access to the activity log, or Azure busy: BY stays "-"
        if who:
            self.app.call_from_thread(self._deployer_found, app.id, who)

    def _deployer_found(self, app_id: str, who: str) -> None:
        app = self.by_id.get(app_id)
        if app is None or app.deployed_by:
            return
        app.deployed_by, app.deployed_by_source = who, "activity log"
        self._cache_dirty = True
        self._dirty = True   # redraw the BY column at the next flush
        if app_id == self._selected_id():
            self._update_preview()

    def action_metrics(self) -> None:
        if app := self._selected():
            self.app.push_screen(InsightsScreen(app))

    def action_toggle_preview(self) -> None:
        self.show_preview = not self.show_preview
        self._update_preview()

    def _filter_choices(self) -> dict[str, list[tuple[str, str]]]:
        scope = [a for a in self.all_apps if not self.env_choice or a.env == self.env_choice]
        statuses = sorted({a.status for a in scope if a.status != PENDING}, key=lambda s: SEVERITY.get(s, 9))
        return {"status": [("Problems (not UP, IDLE or DEPLOYING)", PROBLEMS)]
                          + [(f"{SYMBOL.get(s, '·')} {s}", s) for s in statuses],
                "env_type": [(t, t) for t in sorted({a.env_type or "Unknown" for a in scope})],
                "region": [(r, r) for r in sorted({a.location for a in scope if a.location})]}

    def action_filters(self) -> None:
        current = {"status": self.status_filter, "env_type": self.type_filter, "region": self.region_filter}
        self.app.push_screen(FilterScreen(self._filter_choices(), current), self._filters_chosen)

    def _filters_chosen(self, result: dict | None) -> None:
        if result is None:
            return
        self.status_filter = result.get("status", "")
        self.type_filter = result.get("env_type", "")
        self.region_filter = result.get("region", "")
        self._rebuild()

    def action_clear_filters(self) -> None:
        self.status_filter = self.type_filter = self.region_filter = ""
        self.action_clear_filter()

    def on_click(self, event) -> None:
        if getattr(event, "widget", None) is not None and getattr(event.widget, "id", "") == "pills":
            self.action_filters()

    def info_rows(self):
        shown = list(self._visible())
        scope = [a for a in self.all_apps if not self.env_choice or a.env == self.env_choice]
        bad = [a for a in scope if a.status not in OK_STATES and a.status != "DEPLOYING"]
        deploying = sum(a.status == "DEPLOYING" for a in scope)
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
                ("Problems", f"{len(bad)}" + (f"  ({len(unknown)} unreadable)" if unknown else "")
                 + (f"  · {deploying} deploying" if deploying else ""),
                 f"bold {C_ALERT if bad else C_OK}"),
                self._version_row()]

    def _version_row(self) -> tuple[str, str, str]:
        info = self.app.update_info
        if info:
            return ("Version", f"{VERSION}  ↑ {info.latest} · U", f"bold {C_LABEL}")
        return ("Version", VERSION, "dim")

    def action_upgrade(self) -> None:
        self.app.upgrade()

    def action_restart(self) -> None:
        target = self._selected()
        if not target or not self.app.guard(target.env, "restarting a revision"):
            return
        active = target.active
        if not active:
            self.app.notify(f"{target.name} has no active revision to restart", severity="warning")
            return
        revision = target.primary_revision()

        def confirmed(ok: bool | None) -> None:
            if ok:
                self._restart_selected(target, revision)
        self.app.push_screen(
            ConfirmScreen(f"Restart active revision {revision}\nin {target.env}?\n\n"
                          "All its replicas will be recreated."),
            confirmed)

    @work(thread=True, exit_on_error=False)
    def _restart_selected(self, target: AppInfo, revision: str) -> None:
        try:
            before = self.app.az.replicas(target.id, revision)
            names = [replica.get("name", "") for replica in before if replica.get("name")]
            before_restarts = sum(int(container.get("restartCount") or 0)
                                  for replica in before
                                  for container in (_p(replica, "containers") or []))
        except Exception as exc:
            fail_restart(target, f"restart aborted; could not read current replicas: {exc}")
            self.app.call_from_thread(self._rebuild)
            self.app.call_from_thread(self.app.notify, target.restart_message,
                                      severity="error", timeout=15)
            return
        prepare_restart(target, revision, names, before_restarts)
        self.app.call_from_thread(self._rebuild)
        try:
            self.app.az.restart_revision(target.id, revision)
            target.restart_message = f"restart accepted · waiting for new ready replicas ({revision})"
            self.app.call_from_thread(self._rebuild)
            self.app.call_from_thread(self.app.notify, target.restart_message, timeout=8)
            self.app.call_from_thread(self._watch_restart, target)
        except Exception as exc:
            fail_restart(target, f"restart failed: {exc}")
            self.app.call_from_thread(self._rebuild)
            self.app.call_from_thread(self.app.notify, target.restart_message,
                                      severity="error", timeout=15)

    @work(thread=True, exclusive=True, group="restart-watch", exit_on_error=False)
    def _watch_restart(self, target: AppInfo) -> None:
        while target.restart_state == "restarting":
            if expire_restart(target):
                self.app.call_from_thread(self._rebuild)
                self.app.call_from_thread(self.app.notify, target.restart_message,
                                          severity="error", timeout=15)
                return
            if self.app.screen is not self:
                return
            time.sleep(10)
            if target.restart_state != "restarting" or self.app.screen is not self:
                return
            try:
                replicas = self.app.az.replicas(target.id, target.restart_revision)
            except Exception as exc:
                message = str(exc)
                if "403" in message or "forbidden" in message.lower() or "authorization" in message.lower():
                    fail_restart(target, f"restart requested but readiness could not be verified: {message}")
                    self.app.call_from_thread(self._rebuild)
                    self.app.call_from_thread(self.app.notify, target.restart_message,
                                              severity="error", timeout=15)
                    return
                target.restart_message = (f"restarting {target.restart_revision} · "
                                          f"readiness check failed: {message[:100]}")
                self.app.call_from_thread(self._rebuild)
                continue
            completed = observe_restart(target, [({"name": target.restart_revision}, replicas, "")])
            self.app.call_from_thread(self._rebuild)
            if completed:
                self.app.call_from_thread(self.app.notify, target.restart_message, timeout=10)
                return

    POWER_POLL = 3.0   # seconds between status reads while an app is stopping or starting

    def action_toggle_power(self) -> None:
        target = self._selected()
        if target is not None:
            self._confirm_power(target)

    def _confirm_power(self, target: AppInfo) -> None:
        action = power_action(target)
        if not self.app.guard(target.env, "starting" if action == "start" else "stopping"):
            return
        if power_busy(target):
            self.app.notify(f"{target.name} is still {target.restart_state}", severity="warning")
            return

        def confirmed(ok: bool | None) -> None:
            if ok:
                prepare_power(target, action)
                self._rebuild()
                self._power_selected(target, action)
        self.app.push_screen(ConfirmScreen(power_prompt(target, action)), confirmed)

    @work(thread=True, exit_on_error=False)
    def _power_selected(self, target: AppInfo, action: str) -> None:
        try:
            (self.app.az.start_app if action == "start" else self.app.az.stop_app)(target.id)
        except Exception as exc:
            fail_power(target, action, str(exc))
            self.app.call_from_thread(self._rebuild)
            self.app.call_from_thread(self.app.notify, target.restart_message, severity="error", timeout=15)
            return
        self.app.call_from_thread(self._rebuild)
        self.app.call_from_thread(self.app.notify, f"{action} accepted for {target.name}; waiting for Azure",
                                  timeout=6)
        self._watch_power(target, action)

    @work(thread=True, exclusive=True, group="power-watch", exit_on_error=False)
    def _watch_power(self, target: AppInfo, action: str) -> None:
        while target.restart_state in POWER_STATES:
            if expire_power(target):
                self.app.call_from_thread(self._rebuild)
                self.app.call_from_thread(self.app.notify, target.restart_message, severity="error", timeout=15)
                return
            try:
                done = poll_power(self.app.az, target)
            except Exception as exc:
                target.restart_message = f"{target.restart_state}... status check failed: {str(exc)[:80]}"
                done = False
            self.app.call_from_thread(self._rebuild)
            if done:
                self.app.call_from_thread(self.app.notify, f"{target.name} {target.restart_state}", timeout=8)
                return
            if self.app.screen is not self:
                return   # resumed by on_screen_resume
            time.sleep(self.POWER_POLL)

    def _set_status_message(self, msg: str) -> None:
        self.query_one("#statusbar", Static).update(Text(msg, style="dim"))

    def _first_load_text(self) -> str:
        """Shown instead of an empty table while the very first read (no saved list) is running."""
        if self._busy_since and not self.all_apps:
            return f"{spinner(self._spin)} Reading apps from Azure... (esc cancels)"
        return ""

    def footer_tick(self) -> None:
        """Called by the footer's 1 s tick: keeps 'updated 12s ago' and the spinner current."""
        self._spin += 1
        if self.app.screen is self and (self._busy_since or self.pending or self._loaded_at):
            self._update_statusbar()
            if self._first_load_text():
                self._update_preview()

    def _cancel_first_load(self) -> None:
        """Esc during the first read: stop waiting for it. The thread cannot be killed; its result is ignored."""
        self._generation += 1
        self._busy_since = 0.0
        self.pending = 0
        self._updates.clear()
        for group in ("apps", "status"):
            self.workers.cancel_group(self, group)
        self._last_load = time.monotonic()
        self._set_status_message("Cancelled. The list is read again at the next refresh.")
        self._update_preview()

    def _update_statusbar(self) -> None:
        scope = list(self._visible())
        counts: dict[str, int] = {}
        for a in scope:
            counts[a.status] = counts.get(a.status, 0) + 1
        bar = Text()
        if self.problems_only:
            bar.append(" problems only ", style=f"bold black on {C_LABEL}")
            bar.append("  ")
        for status in sorted(counts, key=lambda s: SEVERITY.get(s, 9)):
            bar.append(f" {counts[status]} ", style="bold")
            bar.append(status_label(status), style=STYLE.get(status, ""))
            bar.append("  ")
        az = self.app.az
        throttled = getattr(az, "throttled_recently", None)
        if throttled and throttled(60):  # only after Azure actually answered 429
            bar.append(f" ⚠ Azure throttled {getattr(az, 'throttled', 0)}× · backing off ",
                       style=f"bold black on {C_WARN}")
            bar.append("  ")
        if self.app.auth_expired:
            bar.append(" ⚠ sign-in expired · press L ", style=f"bold black on {C_ALERT}")
            bar.append("  ")
        if self.failed_subs:
            n = len(self.failed_subs)
            bar.append(f" ⚠ {n} subscription{'s' if n != 1 else ''} failed ", style=f"bold black on {C_WARN}")
            bar.append("  ")
        info = []
        busy = bool(self._busy_since or self.pending)
        first = self._first_load_text()
        if first:
            info.append(first)
        elif self.pending:
            info.append(f"{spinner(self._spin)} checking {self.pending} app(s)...")
        elif busy:
            info.append(f"{spinner(self._spin)} reading from Azure...")
        if self._loaded_at and not first:
            info.append(f"updated {ago(time.monotonic() - self._loaded_at)}")
        if any(a.stale for a in scope):
            info.append("some status is cached or older")
        if self.sort_column:
            info.append(f"sort {self.sort_column}{' desc' if self.sort_reverse else ' asc'}")
        bar.append("  " + " · ".join(info), style="dim")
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
        box.placeholder = "search apps…  (esc clears)"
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
        if (self._first_load_text() and not self.command_mode and not self.query_text
                and not self.query_one("#filter", Input).value):
            self._cancel_first_load()
            return
        self.command_mode = False
        box = self.query_one("#filter", Input)
        box.suggester = None
        box.value, box.placeholder = "", "search apps…  (/)"
        self.query_text = ""
        self._rebuild()
        self.query_one("#apps", DataTable).focus()

    # ---- remembered view (view-state.json) ------------------------------------------------------------------
    VIEW_SAVE_EVERY = 1.0    # seconds: changes are written at most this often

    def _view_path(self) -> str | None:
        return getattr(self.app, "view_state_path", None)

    def _view_start(self) -> None:
        """Restore the saved view (unless --fresh / remember_view = false) and start the debounced saver."""
        self._view_restore_id = ""
        self._view_ready = False         # set once the first app list is in, so a half-started view is not saved
        self._view_saved: dict | None = None
        self._from_cache = False
        if not getattr(self.app.config, "remember_view", True):
            return
        saved = viewstate.load(self._view_path())
        self._view_saved = dict(saved)
        if "env" in saved and not getattr(self.app.config, "env_forced", False):
            self.env_hint = saved["env"].lower()
        self.status_filter = saved.get("status", self.status_filter)
        if saved.get("sort") in {key for _, key, _ in COLUMNS}:
            self.sort_column, self.sort_reverse = saved["sort"], bool(saved.get("reverse", False))
        self.show_preview = saved.get("preview", self.show_preview)
        if "wrap" in saved:
            self.app.view_wrap = saved["wrap"]
        self._view_restore_id = saved.get("app_id", "")
        self.set_interval(self.VIEW_SAVE_EVERY, self._view_save)

    def _view_apps_loaded(self) -> None:
        self._view_ready = True
        if not self._view_restore_id:
            return
        table = self.query_one("#apps", DataTable)
        wanted = self._view_restore_id
        if wanted in table.rows:
            table.move_cursor(row=table.get_row_index(wanted))
            self._view_restore_id = ""
        elif not self._from_cache:
            self._view_restore_id = ""   # the app is gone: keep the default cursor

    def _view_snapshot(self) -> dict:
        return {"env": self.env_choice, "status": self.status_filter, "sort": self.sort_column or "",
                "reverse": self.sort_reverse, "preview": self.show_preview,
                "wrap": bool(getattr(self.app, "view_wrap", False)),
                "app_id": self._view_restore_id or self._selected_id() or ""}

    def _view_save(self) -> None:
        if not self._view_ready or not getattr(self.app.config, "remember_view", True):
            return
        view = self._view_snapshot()
        if view != self._view_saved and viewstate.save(view, self._view_path()):
            self._view_saved = view

    def on_unmount(self) -> None:
        try:
            self._view_save()
        except Exception:
            pass

    def action_notifications(self) -> None:
        self.app.show_notifications()

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen(section=self.HELP_SECTION))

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
        box.placeholder = ("logs|why|metrics|describe|compare <app> · env <x> · sub <x> · problems · all · help · quit"
                           "   (tab completes, enter runs, esc cancels)")
        box.suggester = CommandSuggester(self._command_names)
        box.value = ""
        box.focus()

    def check_action(self, action: str, parameters: tuple) -> bool | None:
        if action == "complete_command":
            return self.command_mode   # tab keeps its normal meaning outside the command line
        return True

    def action_complete_command(self) -> None:
        self.query_one("#filter", Input).action_cursor_right()   # accepts the suggestion shown in grey

    def _run_command(self, raw: str) -> None:
        cmd = parse(raw)
        verb, arg = cmd.verb, cmd.args
        low = arg.lower()
        if verb == "quit":
            self.app.exit()
        elif verb == "help":
            self.action_help()
        elif verb == "all":
            self.env_choice = ""
            self.status_filter = self.type_filter = self.region_filter = ""
        elif verb == "problems":
            self.problems_only = True
        elif verb == "up":
            self.problems_only = False
        elif verb == "sub":
            if not low:
                self.action_context()
                return
            match = next((sub_id for sub_id, name in self.app.sub_names.items()
                          if low in sub_id.lower() or low in name.lower()), "")
            if not match:
                self.app.notify(f"No subscription matches '{low}'", severity="warning")
            else:
                self.app.subscription_filter = [match]
                self.sub_ids = None
                self.load()
        elif verb in APP_VERBS:
            self._command_app_verb(verb, arg)
            return
        elif verb == "env" and not low:
            self.env_choice = ""
        elif verb or low:
            query = low
            match = next((e for e in self.envs if query in e.lower()), "")
            if not match:
                self.app.notify(f"No environment matches '{query}'", severity="warning")
            self.env_choice = match
        self._rebuild()
        self.fetch_statuses()

    def _command_names(self) -> list[str]:
        pool = [a for a in self.all_apps if not self.env_choice or a.env == self.env_choice] or self.all_apps
        return sorted({a.name for a in pool})

    def _command_app_verb(self, verb: str, query: str) -> None:
        """':logs billing' and friends: substring match on the app name; no name means the selected row."""
        if not query:
            target = self._selected()
        else:
            found, ambiguous = match_apps(query, self._command_names())
            if not found:
                self.app.notify(f"No app matches '{query}'", severity="warning")
                return
            if ambiguous:
                self.app.notify(f"'{query}' matches several apps: {', '.join(found)}. Type more of the name.",
                                severity="warning", timeout=6)
                return
            pool = [a for a in self.all_apps if a.name == found[0]]
            target = next((a for a in pool if not self.env_choice or a.env == self.env_choice), pool[0])
        if target is None:
            return
        if verb == "logs":
            self.app.first_replica_then(target, "logs")
        elif verb == "why":
            self.app.push_screen(DiagnoseScreen(target))
        elif verb == "metrics":
            self.app.push_screen(InsightsScreen(target))
        elif verb == "describe":
            self.app.push_screen(DescribeScreen(target))
        elif verb == "compare":
            start_compare(self.app, target, self.all_apps)
        elif verb in ("start", "stop"):
            self._confirm_power(target)

    def action_cycle_env(self) -> None:
        options = [""] + self.envs
        idx = options.index(self.env_choice) if self.env_choice in options else 0
        self.env_choice = options[(idx + 1) % len(options)]
        self._rebuild()
        self.fetch_statuses()

    def action_problems(self) -> None:
        self._set_problems_filter(not self.problems_only)
        if self.problems_only:
            shown = len(list(self._visible()))
            self.app.notify(f"Problems only: {shown} app(s) that are not UP, IDLE or DEPLOYING"
                            if shown else "Problems only: nothing is broken right now", timeout=5)
        else:
            self.app.notify("Showing all apps", timeout=3)

    def _set_problems_filter(self, enabled: bool) -> None:
        self.problems_only = enabled
        self._rebuild()

    def action_cycle_sort(self) -> None:
        if not self._columns:
            return
        index = self._columns.index(self.sort_column) if self.sort_column in self._columns else -1
        self.sort_column = self._columns[(index + 1) % len(self._columns)]
        self.sort_reverse = False
        self._sort_table(self.query_one("#apps", DataTable))
        self._refresh_list_chrome()

    def action_reverse_sort(self) -> None:
        if not self.sort_column:
            self.action_cycle_sort()
            return
        self.sort_reverse = not self.sort_reverse
        self._sort_table(self.query_one("#apps", DataTable))
        self._refresh_list_chrome()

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

    def action_compare(self) -> None:
        if app := self._selected():
            start_compare(self.app, app, self.all_apps)
