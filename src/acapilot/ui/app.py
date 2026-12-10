"""The Textual application: theme, screens, shells, clipboard."""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import webbrowser
from dataclasses import dataclass

from rich.text import Text
from textual import work
from textual.app import App, SystemCommand
from textual.binding import Binding
from textual.theme import Theme
from textual.worker import get_current_worker

from .. import __version__, glyphs, updates
from ..branding import (
    C_ALERT,
    C_BG,
    C_BORDER,
    C_FOCUS,
    C_HOVER,
    C_LABEL,
    C_OK,
    C_PANEL,
    C_SCOPE,
    C_SELECTION,
    C_SURFACE,
    C_VALUE,
)
from ..models import AppInfo
from ..terminal import _flush_console_input, native_copy, open_in_new_terminal
from ..util import _p
from .apps import AppsScreen
from .chrome import K9sScreen, Pet
from .compare import start_compare
from .describe import DescribeScreen
from .detail import AppScreen
from .diagnose import DiagnoseScreen
from .logs import LogScreen
from .operations import OperationTracker

try:
    from textual.app import SuspendNotSupported
except ImportError:  # pragma: no cover
    class SuspendNotSupported(Exception):
        pass

NOTIFY_HISTORY = 100
NOTIFY_DEDUPE_SECONDS = 30.0
NOTIFY_TIMEOUTS = {"information": 4.0, "warning": 8.0, "error": 15.0}
LOG_BUFFER_APPS = 20       # session log history is kept for this many apps (oldest dropped first)
LOG_BUFFER_REPLICAS = 10   # and this many replicas per app


class _Capped(dict):
    """A dict that drops its oldest entries beyond `limit`; values may be capped further by `on_add`."""

    def __init__(self, limit: int, on_add=None) -> None:
        super().__init__()
        self.limit, self.on_add = limit, on_add

    def __setitem__(self, key, value) -> None:
        if key not in self and self.on_add is not None:
            self.on_add(value)
        super().__setitem__(key, value)
        while len(self) > self.limit:
            del self[next(iter(self))]

    def setdefault(self, key, default=None):
        if key not in self:
            self[key] = default
        return self[key]


def _cap_replicas(buffer) -> None:
    """Limit a SessionBuffer to LOG_BUFFER_REPLICAS replicas (replicas restart with new names)."""
    replicas = getattr(buffer, "replicas", None)
    if isinstance(replicas, dict) and not isinstance(replicas, _Capped):
        capped = _Capped(LOG_BUFFER_REPLICAS)
        for key, value in replicas.items():
            capped[key] = value
        buffer.replicas = capped


@dataclass
class NotificationEntry:
    """One remembered notification: shown in the history screen (key n)."""
    when: float            # wall clock, for display
    seen: float            # monotonic time of the latest repeat, for the 30 s window
    severity: str
    title: str
    text: str
    count: int = 1


class Acapilot(App):
    TITLE = "ACAPILOT"
    CSS = f"""
    Screen {{ background: {C_BG}; }}
    #chrome {{ height: 4; padding: 0 1; }}
    #hdr-info {{ width: 1fr; height: 4; }}
    #hdr-side {{ width: 50; height: 4; }}
    #hdr-logo {{ width: 36; height: 4; }}
    #hints {{ height: 1; padding: 0 1; }}
    .-zoom #chrome, .-zoom #preview {{ display: none; }}
    #dialog Horizontal {{ height: auto; margin-top: 1; }}
    #frame {{
        height: 1fr; border: round {C_BORDER};
        border-title-align: center; border-subtitle-align: right;
    }}
    #filterbar {{ height: 1; padding: 0 1; }}
    #filter {{ width: 44; height: 1; border: none; padding: 0 1; background: {C_PANEL}; }}
    #filter:focus {{ background: {C_FOCUS}; }}
    #pills {{ width: 1fr; height: 1; padding-left: 2; }}
    #preview {{ height: auto; max-height: 6; padding: 0 1; border-top: solid {C_BORDER}; }}
    #statusbar {{ height: 1; padding: 0 1; }}
    #crumbs {{ height: auto; padding: 0 1; }}
    #info {{ height: auto; padding: 0 1; }}
    DataTable {{ height: 1fr; background: {C_BG}; }}
    DataTable > .datatable--header {{ background: {C_BG}; color: {C_VALUE}; text-style: bold; }}
    DataTable > .datatable--cursor {{ background: {C_OK}; color: {C_BG}; text-style: bold; }}
    DataTable > .datatable--hover {{ background: {C_HOVER}; }}
    Log, RichLog {{ height: 1fr; background: {C_BG}; }}
    TabbedContent {{ height: 1fr; }}
    TabbedContent ContentSwitcher {{ height: 1fr; }}
    TabPane {{ height: 1fr; padding: 0 1; }}
    Tabs {{ background: {C_BG}; }}
    #traffic, #rules {{ height: auto; max-height: 14; margin-top: 1; }}
    #ctrs {{ height: auto; max-height: 10; }}
    #ctr_scroll {{ height: 1fr; margin-top: 1; }}
    #raw {{ height: 1fr; }}
    #charts {{ height: auto; padding: 1 1 0 1; }}
    #changes-title {{ height: 1; margin-top: 1; }}
    #changes {{ height: 1fr; }}
    ConfirmScreen, HelpScreen, PackageFolderScreen, FilterScreen, PickAppScreen {{ align: center middle; }}
    #pick {{ height: auto; max-height: 20; margin: 1 0; }}
    #dialog {{ width: 70; height: auto; padding: 1 2; border: thick {C_LABEL}; background: $surface; }}
    #help {{ width: 88; height: 80%; padding: 1 2; border: round {C_BORDER}; background: $surface; }}
    """

    # Priority, so it wins over each screen's own Esc (back / clear filter), but only while the screen is zoomed.
    BINDINGS = [Binding("escape", "unzoom", "Unzoom", show=False, priority=True)]

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "unzoom":
            return isinstance(self.screen, K9sScreen) and self.screen.has_class("-zoom")
        return super().check_action(action, parameters)

    def action_unzoom(self) -> None:
        if isinstance(self.screen, K9sScreen):
            self.screen.action_unzoom()

    def __init__(self, az, env: str, subscriptions: list[str], refresh: int, parallel: int,
                 shell: str, mock: bool, exec_mode: str = "auto", config=None) -> None:
        from ..config import Config
        from ..governance import attach
        config = config or Config()
        if not hasattr(config, "governance"):
            attach(config)
        glyphs.configure(config.glyphs)   # before super().__init__, which picks the driver class
        super().__init__()
        self.config = config
        self.az, self.initial_env, self.subscription_filter = az, env, subscriptions
        self.refresh_secs, self.parallel, self.shell, self.mock = refresh, parallel, shell, mock
        self.exec_mode = exec_mode
        self.context_name = "loading…"
        self.user_name = "loading…"
        self.sub_names: dict[str, str] = {}
        self.alert = False
        self.theme_switch = ""     # set by switch_theme: the preset to redraw with (cli.py restarts the screen)
        self._auth_notice_shown = False
        self.update_info: updates.UpdateInfo | None = None
        # app id -> evidence.SessionBuffer; log history for this session, memory only, capped (oldest dropped)
        self.log_buffers: dict = _Capped(LOG_BUFFER_APPS, _cap_replicas)
        self.operations = OperationTracker()   # restart / start / stop progress by app id (operations.py)
        self.auth_expired = False    # set when Azure says the sign-in expired; shown in the status bar until L
        self._auth_banner_at = 0.0
        self.crash_log = None
        self.notification_history: list[NotificationEntry] = []
        self._notify_lock = threading.Lock()
        # Remembered view (view-state.json): the path can be redirected, which keeps tests off the real home.
        self.view_state_path: str | None = os.environ.get("ACAPILOT_VIEW_STATE") or None
        self.view_wrap = False   # log screen wrap, remembered with the rest of the view

    def notify(self, message, *, title: str = "", severity="information", timeout: float | None = None,
               markup: bool = True) -> None:
        """Show a toast and keep it in the history. The same text within 30 s counts up instead of repeating."""
        text, now = str(message), time.monotonic()
        with self._notify_lock:
            for entry in reversed(self.notification_history):
                if now - entry.seen > NOTIFY_DEDUPE_SECONDS:
                    break
                if entry.text == text:
                    entry.count += 1
                    entry.seen = now
                    return
            self.notification_history.append(NotificationEntry(time.time(), now, str(severity), title, text))
            del self.notification_history[:-NOTIFY_HISTORY]
        if timeout is None:
            timeout = NOTIFY_TIMEOUTS.get(str(severity), self.NOTIFICATION_TIMEOUT)
        super().notify(message, title=title, severity=severity, timeout=timeout, markup=markup)

    def show_notifications(self) -> None:
        from .modals import NotificationsScreen
        if not isinstance(self.screen, NotificationsScreen):
            self.push_screen(NotificationsScreen())

    def operation_changed(self, app_id: str, toast: str = "", severity: str = "information", revisions=None,
                          timeout: float | None = None) -> None:
        """A restart / start / stop changed: every screen that shows the app redraws it from the tracker."""
        op = self.operations.get(app_id)
        for screen in list(self.screen_stack):
            handler = getattr(screen, "on_operation_changed", None)
            if handler is not None:
                try:
                    handler(app_id, op, revisions)
                except Exception:
                    if screen.is_attached:
                        raise
        if toast:
            self.notify(toast, severity=severity, timeout=timeout)

    def remember_wrap(self, wrapped: bool) -> None:
        self.view_wrap = wrapped

    def get_driver_class(self):
        """In safe glyph mode, write look-alikes for characters Windows console fonts cannot draw (glyphs.py)."""
        base = super().get_driver_class()
        return glyphs.safe_driver(base) if glyphs.safe() else base

    def on_mount(self) -> None:
        import asyncio

        from ..executors import SplitExecutor
        # Textual's timers and our Azure reads must not share one small thread pool (see executors.py)
        asyncio.get_running_loop().set_default_executor(SplitExecutor())
        self.register_theme(Theme(
            name="k9s", dark=True, primary=C_BORDER, secondary=C_SCOPE, accent=C_LABEL,
            success=C_OK, warning=C_LABEL, error=C_ALERT,
            background=C_BG, surface=C_SURFACE, panel=C_PANEL, foreground=C_VALUE,
            variables={
                # Keep Textual's mouse selection readable in dark terminals. The
                # default foreground is transparent, which hides selected logs.
                "screen-selection-background": C_SELECTION,
                "screen-selection-foreground": C_VALUE,
            }))
        self.theme = "k9s"
        self.push_screen(AppsScreen(self.initial_env))
        self._start_watchdog()
        if self.config.note:
            self.notify(f"{self.config.note}\nRun 'acapilot doctor' for details.", title="Settings",
                        severity="warning", timeout=15)
        self.load_context()
        if self.config.check_updates and not self.mock:
            self.check_for_updates()

    # ---- reliability
    def _handle_exception(self, error: Exception) -> None:
        """Crash safety net: save a crash log (no local variables, secrets masked) and exit with a short message
        instead of Textual's full traceback, which shows local variables that can hold access tokens."""
        from .. import crash
        try:
            context = {"screen": type(self.screen).__name__}
        except Exception:
            context = {}
        self.crash_log = crash.write_crash_log(error, context)
        try:
            self._return_code = 1
            if self._exception is None:  # keep Textual's test harness behaviour: it re-raises the first error
                self._exception = error
                self._exception_event.set()
            self.bell()
            self._exit_renderables.append(Text(crash.friendly_message(error, self.crash_log)))
            self._close_messages_no_wait()
        except AttributeError:  # a Textual version without these internals: fall back to its own handling
            super()._handle_exception(error)

    def report_azure_error(self, exc: BaseException) -> bool:
        """Turn sign-in problems into one clear banner. True when handled (callers skip their own message)."""
        from ..azure import AuthExpiredError, CliMissingError
        if isinstance(exc, CliMissingError):
            if time.monotonic() - self._auth_banner_at > 300:
                self._auth_banner_at = time.monotonic()
                self.notify(str(exc), title="Azure CLI missing", severity="error", timeout=30)
            return True
        if isinstance(exc, AuthExpiredError):
            first = not self.auth_expired
            self.auth_expired = True
            if first or time.monotonic() - self._auth_banner_at > 300:
                self._auth_banner_at = time.monotonic()
                self.notify("Your Azure sign-in has expired or is missing.\nPress L to sign in again; acapilot "
                            "keeps showing the last known data until then.", title="Sign in again",
                            severity="error", timeout=30)
            if isinstance(self.screen, K9sScreen):
                self.screen.refresh_chrome()
            return True
        return False

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        yield SystemCommand("Notifications", "Show recent messages (n on the apps and detail screens)",
                            self.show_notifications)
        if not isinstance(screen, AppsScreen):
            return
        apps_screen = screen
        yield SystemCommand("Refresh apps", "Reload inventory and statuses", apps_screen.action_reload)
        yield SystemCommand("Search apps", "Focus app search", apps_screen.action_filter)
        yield SystemCommand("Show problems", "Filter to apps that need attention",
                            lambda: apps_screen._set_problems_filter(True))
        yield SystemCommand("Choose subscriptions", "Change the subscription scope", apps_screen.action_context)
        yield SystemCommand("Clear filters", "Show all apps and environments", apps_screen.action_clear_filters)
        yield SystemCommand("Next environment", "Cycle to the next environment", apps_screen.action_cycle_env)
        yield SystemCommand("Toggle preview", "Show or hide the selected app preview",
                            apps_screen.action_toggle_preview)
        for target in apps_screen.all_apps:
            label = f"{target.name} · {target.env}"
            yield SystemCommand(f"Open {label}", "Show revisions and replicas",
                                lambda target=target: self.push_screen(AppScreen(target)))
            yield SystemCommand(f"Why {label}", "Open the evidence-based diagnosis",
                                lambda target=target: self.push_screen(DiagnoseScreen(target)))
            yield SystemCommand(f"Compare {label}", "Compare this app with the same app in another environment",
                                lambda target=target: start_compare(self, target, apps_screen.all_apps))
            yield SystemCommand(f"Describe {label}", "Show app configuration",
                                lambda target=target: self.push_screen(DescribeScreen(target)))
            yield SystemCommand(f"Logs {label}", "Choose a running replica and follow its logs",
                                lambda target=target: self.first_replica_then(target, "logs"))
            yield SystemCommand(f"Portal {label}", "Open the app in the Azure portal",
                                lambda target=target: self.open_portal(target))
            if target.fqdn:
                yield SystemCommand(f"URL {label}", "Open the app endpoint",
                                    lambda target=target: self.open_url(target))

    @work(thread=True, group="context", exit_on_error=False)
    def load_context(self) -> None:
        """Header info: which subscriptions and which user we are looking through."""
        self.call_from_thread(self._pet_react, "working")
        try:
            subs = self.az.subscriptions()
            wanted = [x.lower() for x in self.subscription_filter]
            names = [s.get("displayName", s["subscriptionId"]) for s in subs
                     if not wanted or s["subscriptionId"].lower() in wanted
                     or s.get("displayName", "").lower() in wanted]
            context = names[0] if len(names) == 1 else f"{len(names)} subscriptions"
            by_id = {s["subscriptionId"]: s.get("displayName", s["subscriptionId"]) for s in subs}
            user = self.az.identity()
        except Exception as exc:
            context, user, by_id = f"error: {exc}"[:40], "-", {}
            self.call_from_thread(self._pet_react, "error", 5.0)
            self.call_from_thread(self.report_azure_error, exc)

        def apply() -> None:
            self.context_name, self.user_name, self.sub_names = context, user, by_id
            if user != "-":
                self._pet_react("success")
            if isinstance(self.screen, K9sScreen):
                self.screen.refresh_chrome()
            if not self.mock and not self._auth_notice_shown:
                self._auth_notice_shown = True
                if user == "-":
                    self.notify("No active Azure CLI login. Press L to sign in or K to log out.",
                                severity="warning", timeout=10)
                else:
                    self.notify("Using the cached Azure CLI session. Press L to sign in again or K to log out.",
                                timeout=8)
        self.call_from_thread(apply)

    # ---- updates (internal Chocolatey feed)
    @work(thread=True, exclusive=True, group="updates", exit_on_error=False)
    def check_for_updates(self, manual: bool = False) -> None:
        """Ask Chocolatey whether the internal feed has a newer acapilot. Silent unless the user asked."""
        say = lambda *a, **kw: self.call_from_thread(self.notify, *a, **kw)  # noqa: E731
        source = self.config.update_source
        where = updates.describe_source(source)
        if manual:
            say(f"Checking {where} for a new version…", timeout=4)
        result = updates.lookup(source)
        info = None
        if updates.should_offer(result.latest, __version__):
            info = updates.UpdateInfo(__version__, result.latest, updates.upgrade_command(
                source, result.latest, updates.is_retired(__version__)))

        def apply() -> None:
            self.update_info = info
            if isinstance(self.screen, K9sScreen):
                self.screen.refresh_chrome()
            if info:
                self.notify(f"acapilot {info.latest} is available (you have {info.current}). Press U to upgrade.",
                            timeout=15)
            elif not manual:
                return
            elif result.error:
                self.notify(f"Could not check {where} for updates: {result.error}", severity="error", timeout=12)
            elif not result.latest:
                reason = (f"No acapilot package was found in {where}. Put the acapilot .nupkg from the release "
                          "zip in that folder (or run install.ps1), or choose another folder:"
                          if source else "No update folder is set up yet.")
                self.ask_package_folder(reason)
            else:
                self.notify(f"You are on the latest version ({__version__}). "
                            f"Newest in {where}: {result.latest}.\n"
                            "If a newer release exists on GitHub, its .nupkg has not been added to that source yet.",
                            timeout=12)
        self.call_from_thread(apply)

    def ask_package_folder(self, reason: str = "") -> None:
        """Ask where packages are kept, save it as update_source in the config file, and check again."""
        from .. import config as config_mod
        from .modals import PackageFolderScreen

        def chosen(folder: str | None) -> None:
            if not folder:
                return
            try:
                path = config_mod.set_value("update_source", folder, self.config.path or None)
            except (OSError, ValueError) as exc:
                self.notify(f"Could not save the folder: {exc}", severity="error", timeout=12)
                return
            self.config.update_source, self.config.path = folder, path
            self.notify(f"Saved update_source = '{folder}' in {path}.", timeout=8)
            self.check_for_updates(manual=True)
        self.push_screen(PackageFolderScreen(self.config.update_source, reason), chosen)

    def upgrade(self) -> None:
        """U: install the pending update, or check for one if none is known yet."""
        if self.mock:
            self.notify("Mock mode: would check the internal feed and run choco upgrade.", timeout=5)
            return
        info = self.update_info
        if updates.installed_portable() and not updates.choco_available():
            self.copy_to_clipboard(updates.RELEASES_URL)
            self.notify(updates.PORTABLE_UPGRADE + "\nThe download link is copied to the clipboard.",
                        title="Upgrade", timeout=20)
            return
        if info is None:
            self.check_for_updates(manual=True)
            return
        if not updates.installed_via_choco():
            self.copy_to_clipboard(info.command)
            self.notify(f"This copy was not installed by Chocolatey, so it cannot upgrade itself.\n"
                        f"Command copied to the clipboard:  {info.command}", severity="warning", timeout=12)
            return
        from .modals import ConfirmScreen

        def confirmed(ok: bool | None) -> None:
            if not ok:
                return
            try:
                updates.launch_upgrade(self.config.update_source, version=info.latest,
                                       allow_downgrade=updates.is_retired(info.current))
            except Exception as exc:
                self.copy_to_clipboard(info.command)
                self.notify(f"Could not start the upgrade ({exc}). Command copied to the clipboard.",
                            severity="error", timeout=12)
                return
            self.exit()
        self.push_screen(ConfirmScreen(
            f"Upgrade acapilot {info.current} → {info.latest}?\n\n"
            "acapilot will close and an administrator window (UAC prompt) will run:\n"
            f"  {info.command}\n\nStart acapilot again afterwards."), confirmed)

    def _pet_react(self, state: str, hold: float = 3.0) -> None:
        """Keep status animation optional when a screen has not mounted yet."""
        try:
            self.screen.query_one(Pet).react(state, hold)
        except Exception:
            pass

    def auth_action(self, action: str) -> bool:
        """Run Azure CLI authentication interactively without storing credentials in acapilot."""
        if self.mock:
            self.notify(f"Mock mode: would run az {action}.", timeout=5)
            return False
        az = shutil.which("az")
        if not az:
            self.notify("Azure CLI (az) not found on PATH.", severity="error", timeout=10)
            return False
        try:
            with self.suspend():
                result = subprocess.run([az, action], check=False)
        except SuspendNotSupported:
            self.notify("This terminal cannot run interactive Azure CLI authentication.",
                        severity="error", timeout=10)
            return False
        except OSError as exc:
            self.notify(f"Could not run Azure CLI: {exc}", severity="error", timeout=10)
            return False
        if result.returncode:
            self.notify(f"az {action} failed with exit code {result.returncode}.",
                        severity="error", timeout=10)
            return False
        self.auth_expired = False
        getattr(self.az, "reset_auth", lambda: None)()
        self.notify(f"Azure CLI {action} completed. Refreshing the current context.", timeout=5)
        self.load_context()
        if isinstance(self.screen, AppsScreen):
            self.screen.sub_ids = None
            self.screen.load()
        return True

    def login(self) -> None:
        self.auth_action("login")

    def logout(self) -> None:
        if self.auth_action("logout") and not self.mock:
            self.exit()

    @work(thread=True, exclusive=True, group="context-picker", exit_on_error=False)
    def open_context_picker(self, selected_subscription: str, callback) -> None:
        """Refresh subscriptions before opening the subscription picker."""
        try:
            subscriptions = self.az.subscriptions(max_age=0.0)
            names = {
                item["subscriptionId"]: item.get("displayName", item["subscriptionId"])
                for item in subscriptions
            }
        except Exception as exc:
            self.call_from_thread(self.notify, f"Could not load subscriptions: {exc}",
                                  severity="error", timeout=12)
            return
        self.call_from_thread(callback, names, selected_subscription)

    # ---- clipboard
    def copy_to_clipboard(self, text: str) -> None:
        super().copy_to_clipboard(text)  # OSC 52: works in Windows Terminal and most modern terminals
        if not self.mock:
            native_copy(text)            # also the OS clipboard, for terminals without OSC 52

    def _start_watchdog(self) -> None:
        """Write a stall report when the screen stops answering (see stall.py). Facts only, no app names or logs."""
        from .. import stall
        if not stall.enabled():
            return
        self.watchdog = stall.Watchdog(context=self._stall_facts, on_report=self._stall_over)
        self.watchdog.start()
        self.set_interval(0.25, self.watchdog.beat)

    def _stall_facts(self) -> dict:
        screen = self.screen_stack[-1] if self.screen_stack else None
        facts = {"screen": type(screen).__name__ if screen else "?",
                 "screens open": len(self.screen_stack),
                 "azure calls so far": getattr(self.az, "calls", "?"),
                 "throttled (429) so far": getattr(self.az, "throttled", "?"),
                 "background workers": sum(1 for w in self.workers if not w.is_finished)}
        all_apps = getattr(screen, "all_apps", None)
        if all_apps is not None:
            facts["apps loaded"] = len(all_apps)
        return facts

    def _stall_over(self, path, seconds: float) -> None:
        try:
            self.call_from_thread(self.notify, f"The screen was stuck for about {seconds:.0f} s. Details were saved "
                                  f"for support: {path}", severity="warning", timeout=15)
        except Exception:
            pass   # the app is closing

    def on_unmount(self) -> None:
        watchdog = getattr(self, "watchdog", None)
        if watchdog is not None:
            watchdog.stop()

    def choose_theme(self, name: str = "") -> None:
        """Ask which theme (or take NAME from ':theme NAME'). Colours are applied when the screen is redrawn."""
        from .. import branding
        from .modals import ThemeScreen
        name = name.strip().lower()
        if name:
            if name not in branding.PRESETS:
                self.notify(f"No theme named {name!r}. Choose one of: {', '.join(branding.PRESETS)}",
                            severity="warning")
                return
            self.switch_theme(name)
            return
        self.push_screen(ThemeScreen(branding.ACTIVE_PRESET),
                         lambda chosen: self.switch_theme(chosen) if chosen else None)

    def switch_theme(self, name: str) -> None:
        """Remember the theme in the config file, then leave so the caller can redraw with it (cli.py loops)."""
        from .. import branding
        from .. import config as config_mod
        if name == branding.ACTIVE_PRESET:
            self.notify(f"Already using the {name} theme")
            return
        try:
            config_mod.set_value("theme_preset", name, self.config.path or None)
        except Exception as exc:
            self.notify(f"The theme is used for now but could not be saved: {exc}", severity="warning")
        self.theme_switch = name
        self.exit()

    def copy_text(self, text: str, what: str = "text") -> None:
        self.copy_to_clipboard(text)
        self.notify(f"Copied {what} to clipboard")

    # ---- safety
    def is_read_only(self, env: str) -> bool:
        from ..governance import denied
        return bool(denied(self.config, env, "restart"))

    def guard(self, env: str, what: str, action: str = "", resource: str = "") -> bool:
        """Block writes in protected environments (prod by default). True means 'go ahead'."""
        from .. import audit, governance
        action = action or {
            "restarting a revision": "restart",
            "starting": "start",
            "stopping": "stop",
            "opening a shell": "shell",
            "editing environment variables": "edit_environment_variables",
            "showing secret values": "secret_read",
        }.get(what, "")
        if not action:
            if self.is_read_only(env):
                self.notify(f"{env} is read-only in your config, so {what} is blocked here.",
                            severity="warning", timeout=10)
                return False
            return True
        reason = governance.denied(self.config, env, action)
        if reason:
            if action in governance.AUDITABLE_ACTIONS:
                try:
                    audit.blocked(resource, action, actor=getattr(self, "user_name", ""))
                except OSError:
                    self.notify("Could not write the local audit log; the blocked attempt could not be recorded.",
                                severity="error", timeout=10)
            self.notify(f"{env} is protected by policy, so {what} is blocked here. {reason}",
                        severity="warning", timeout=10)
            return False
        return True

    def audit_intent(self, app_id: str, action: str, changed_fields=(), env: str = "", notify=None) -> str | None:
        """Write intent before the remote action; an audit failure prevents the mutation."""
        from .. import audit, governance

        def report(message: str, severity: str, timeout: int) -> None:
            if notify:
                notify(self.notify, message, severity=severity, timeout=timeout)
            else:
                self.notify(message, severity=severity, timeout=timeout)

        reason = governance.denied(self.config, env, action)
        if reason:
            try:
                audit.blocked(app_id, action, actor=getattr(self, "user_name", ""))
            except OSError:
                report("Could not write the local audit log; the blocked attempt could not be recorded.",
                       "error", 10)
            message = f"{env} is protected by policy; {action} was blocked. {reason}"
            report(message, "warning", 10)
            return None
        try:
            return audit.intent(app_id, action, changed_fields, actor=getattr(self, "user_name", ""))
        except OSError as exc:
            message = f"Could not write the local audit log; {action} was not attempted ({type(exc).__name__})."
            report(message, "error", 12)
            return None

    def audit_outcome(self, event_id: str, app_id: str, action: str, result: str, notify=None) -> None:
        from .. import audit
        try:
            audit.outcome(event_id, app_id, action, result, actor=getattr(self, "user_name", ""))
        except OSError:
            message = f"{action} was attempted, but its completion could not be written to the local audit log."
            if notify:
                notify(self.notify, message, severity="error", timeout=15)
            else:
                self.notify(message, severity="error", timeout=15)

    def context_for(self, app: AppInfo | None) -> str:
        """Subscription name of the selected app, like the context line in k9s."""
        if app and (name := self.sub_names.get(app.sub)):
            return name
        return self.context_name

    def open_portal(self, app: AppInfo) -> None:
        webbrowser.open(f"https://portal.azure.com/#resource{app.id}")

    def open_url(self, app: AppInfo) -> None:
        if app.fqdn:
            webbrowser.open(f"https://{app.fqdn}")
        else:
            self.notify("This app has no ingress URL", severity="warning")

    # ---- replicas, logs, shell
    def first_replica_then(self, app: AppInfo, what: str) -> None:
        """Logs or shell for the first running container. Only the latest request counts, and its result is dropped
        when the screen that asked is no longer on top (l, l, m must not stack log screens)."""
        from textual.command import CommandPalette
        asker = self.screen
        if isinstance(asker, CommandPalette) and len(self.screen_stack) > 1:
            asker = self.screen_stack[-2]   # the palette closes before the result arrives
        self._first_replica(app, what, asker)

    @work(thread=True, group="pick", exclusive=True, exit_on_error=False)
    def _first_replica(self, app: AppInfo, what: str, asker) -> None:
        worker = get_current_worker()
        try:
            if not app.revisions:
                app.apply_revisions(self.az.revisions(app.id))
            rev = app.primary_revision()
            replicas = self.az.replicas(app.id, rev) if rev else []
        except Exception as exc:
            if not worker.is_cancelled:
                self.call_from_thread(self.notify, f"{app.name}: {exc}", severity="error", timeout=10)
            return
        if worker.is_cancelled:
            return
        for rep in replicas:
            for c in _p(rep, "containers") or []:
                self.call_from_thread(self._replica_found, worker, asker, what, (app, rev, rep["name"], c["name"]))
                return
        self.call_from_thread(self.notify, f"{app.name} has no running replicas (scaled to zero?)",
                              severity="warning")

    def _replica_found(self, worker, asker, what: str, target: tuple) -> None:
        if worker.is_cancelled or self.screen is not asker:
            return   # a newer request replaced this one, or the user moved on
        if what == "logs":
            self.push_screen(LogScreen(*target))
        else:
            self.exec_into(*target, inline=(what == "shell_here"))

    def exec_into(self, app: AppInfo, revision: str, replica: str, cname: str, inline: bool = False,
                  confirmed: bool = False) -> None:
        if not self.guard(app.env, "opening a shell", "shell", app.id):
            return
        from .. import governance
        if governance.requires_shell_confirmation(self.config, app.env) and not confirmed:
            from .modals import ConfirmScreen
            from .restart import production_warning

            def answered(ok: bool | None) -> None:
                if ok:
                    self.exec_into(app, revision, replica, cname, inline=inline, confirmed=True)
            self.push_screen(ConfirmScreen(f"Open a shell in {app.name}\nin {app.env}?\n\n"
                                           f"replica {replica} · container {cname}{production_warning(app.env)}"),
                             answered)
            return
        args = ["containerapp", "exec", "-n", app.name, "-g", app.rg, "--subscription", app.sub,
                "--revision", revision, "--replica", replica, "--container", cname, "--command", self.shell]
        pretty = "az " + " ".join(args)
        mode = "inline" if inline else self.exec_mode
        if self.mock:
            where = "in this terminal" if mode == "inline" else "in a new terminal tab"
            self.notify(f"mock mode, would run {where}:\n{pretty}", timeout=8)
            return
        if not shutil.which("az"):
            self.notify("Azure CLI (az) not found on PATH", severity="error")
            return
        event_id = self.audit_intent(app.id, "shell", env=app.env)
        if not event_id:
            return
        if mode in ("auto", "window"):
            try:
                where = open_in_new_terminal(f"{app.name} ({app.env})", ["az", *args])
                self.audit_outcome(event_id, app.id, "shell", "succeeded")
                self.notify(f"Shell for {app.name} opened in {where}.\nThis view keeps running.", timeout=8)
                return
            except Exception as exc:
                self.audit_outcome(event_id, app.id, "shell", "failed")
                if mode == "window":
                    self.copy_to_clipboard(pretty)
                    self.notify(f"Couldn't open a new terminal ({exc}). Command copied to clipboard.",
                                severity="error", timeout=12)
                    return
                self.notify(f"Couldn't open a new terminal ({exc}); opening the shell here.", severity="warning")
                event_id = self.audit_intent(app.id, "shell", env=app.env)
                if not event_id:
                    return
        try:
            self._exec_here(args, pretty)
        except Exception:
            self.audit_outcome(event_id, app.id, "shell", "failed")
            raise
        self.audit_outcome(event_id, app.id, "shell", "succeeded")

    def _exec_here(self, args: list[str], pretty: str) -> None:
        az = shutil.which("az") or "az"
        try:
            with self.suspend():
                time.sleep(0.2)
                _flush_console_input()
                print(f"\n> {pretty}\n  leave the shell with 'exit' or Ctrl+D to come back to acapilot\n", flush=True)
                result = subprocess.run([az, *args])
                print(f"\nShell closed (exit code {result.returncode}). Press Enter to return to acapilot…",
                      flush=True)
                try:
                    input()
                except EOFError:
                    pass
        except SuspendNotSupported:
            self.copy_to_clipboard(pretty)
            self.notify("This terminal can't hand over to a shell. Command copied to clipboard.",
                        severity="warning", timeout=10)
