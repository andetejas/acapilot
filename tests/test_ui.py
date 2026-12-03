"""End-to-end smoke tests driving the real UI against mock Azure data."""
import asyncio
import time

from textual.css.query import NoMatches
from textual.widgets import DataTable, Log, Select, TabbedContent

from acapilot import viewstate
from acapilot.config import Config
from acapilot.constants import PENDING
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.describe import DescribeScreen
from acapilot.ui.detail import AppScreen
from acapilot.ui.logs import LogScreen
from acapilot.ui.modals import NotificationsScreen


def run(coro):
    return asyncio.run(coro())


def make_app(**kw):
    cfg = Config(**kw) if kw else Config()
    return Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=cfg)


def test_app_list_loads_and_filters():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            table = screen.query_one("#apps", DataTable)
            assert await wait_until(pilot, lambda: table.row_count > 0 and all(
                a.status != PENDING for a in screen.all_apps if a.env == screen.env_choice))
            assert table.row_count > 0
            assert all(a.status != PENDING for a in screen.all_apps if a.env == screen.env_choice)
            # environment jumps
            await pilot.press("0")
            assert await wait_until(pilot, lambda: screen.env_choice == "")
            await pilot.press("1")
            assert await wait_until(pilot, lambda: screen.env_choice == screen.envs[0])
            # problems filter never shows healthy apps
            await pilot.press("p")
            assert await wait_until(pilot, lambda: screen.status_filter == "problems")
            assert all(a.status not in ("UP", "IDLE", PENDING) for a in screen._visible())
            await pilot.press("p")
            assert await wait_until(pilot, lambda: screen.status_filter == "")
    run(scenario)


def test_detail_screen_opens_with_all_revisions():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen)
                                    and app.screen.query("#replicas"))
            table = app.screen.query_one("#replicas", DataTable)
            assert table.row_count >= 1  # a loading row appears immediately, never blank

            def loaded(inactive):
                return any(e.text.endswith(" including inactive") == inactive and " revision(s)" in e.text
                           for e in app.notification_history)
            assert await wait_until(pilot, lambda: loaded(True))
            assert isinstance(app.screen, AppScreen)
            assert app.screen.show_all
            assert table.row_count >= 1
            await pilot.press("a")
            assert await wait_until(pilot, lambda: loaded(False))
            assert not app.screen.show_all
    run(scenario)


def test_describe_tabs_and_secret_masking():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("d")
            assert await wait_until(pilot, lambda: isinstance(app.screen, DescribeScreen) and app.screen.data)
            screen = app.screen
            assert isinstance(screen, DescribeScreen)
            await pilot.press("4")
            envs = screen.query_one("#envs", DataTable)
            assert await wait_until(pilot, lambda: screen.query_one("#tabs", TabbedContent).active == "env"
                                    and envs.row_count > 0)
            values = [str(envs.get_row_at(i)[2]) for i in range(envs.row_count)]
            assert any("•" in v for v in values), "secret env vars must start masked"
            await pilot.press("s")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
            await pilot.press("y")  # confirm dialog
            assert await wait_until(pilot, lambda: app.screen is screen and screen.secret_values is not None)
            values = [str(envs.get_row_at(i)[2]) for i in range(envs.row_count)]
            assert not any("•" in v for v in values), "values should be visible after confirming"
            await pilot.press("7")
            assert await wait_until(pilot, lambda: screen.query_one("#tabs", TabbedContent).active == "json")
            assert screen.query_one("#tabs", TabbedContent).active == "json"
    run(scenario)


def test_logs_are_coloured_and_copyable():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("l")
            assert await wait_until(pilot, lambda: isinstance(app.screen, LogScreen)
                                    and app.screen.query_one("#log", Log).line_count > 0 and app.screen.n_err > 0)
            screen = app.screen
            assert isinstance(screen, LogScreen)
            assert screen.query_one("#log", Log).line_count > 0
            assert screen.n_err > 0, "the mock stream contains errors"
            theme = app.get_theme("k9s")
            assert theme.variables["screen-selection-foreground"] == "#ffffff"
            assert theme.variables["screen-selection-background"] == "#264f78"
            await pilot.press("y")
            assert await wait_until(pilot, lambda: app._clipboard)
            await pilot.press("e")
            assert await wait_until(pilot, lambda: screen.errors_only)
    run(scenario)


def test_read_only_environment_blocks_writes():
    async def scenario():
        app = make_app(read_only=["*"])
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            assert app.is_read_only("demo-aca-dev")
            assert not app.guard("demo-aca-dev", "restarting")
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            await pilot.press("R")  # restart must not open a confirmation dialog
            await pilot.pause(0.3)  # settle: give a (wrong) confirmation dialog the chance to open
            assert isinstance(app.screen, AppScreen)
    run(scenario)


def test_app_list_restart_is_confirmed_and_tracks_mock_revision():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            assert await wait_until(pilot, lambda: screen.query_one("#apps", DataTable).row_count > 0
                                    and screen._selected() is not None and screen._selected().active
                                    and screen._selected().status != PENDING)
            target = screen._selected()
            revision = target.primary_revision()
            await pilot.press("R")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
            await pilot.press("y")
            assert await wait_until(pilot, lambda: "restart accepted" in target.restart_message, timeout=30)
            assert target.restart_state == "restarting"
            assert app.az.restart_generation[(target.id, revision)] == 1
            assert "restart accepted" in target.restart_message
    run(scenario)


def test_help_screen_opens_and_closes():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("question_mark")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "HelpScreen")
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "AppsScreen")
    run(scenario)


def test_context_picker_and_auth_shortcuts_are_visible():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("g")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "ContextScreen"
                                    and len(app.screen.subscriptions) == 2)
            assert len(app.screen.subscriptions) == 2
            await type_into(pilot, "#subscription-search", "0000")

            def labels_now():
                return [str(option[0]) for option in app.screen.query_one("#context-subscription", Select)._options]
            assert await wait_until(pilot, lambda: any("0000-mock" in label for label in labels_now())
                                    and not any("0001-mock" in label for label in labels_now()))
            labels = labels_now()
            assert any("0000-mock" in label for label in labels)
            assert not any("0001-mock" in label for label in labels)
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "AppsScreen")
            await pilot.press("L")
            assert await wait_until(pilot, lambda: any(n.text == "Mock mode: would run az login."
                                                       for n in app.notification_history))
            await pilot.press("K")
            assert await wait_until(pilot, lambda: any(n.text == "Mock mode: would run az logout."
                                                       for n in app.notification_history))
    run(scenario)


def test_sub_command_opens_keyboard_subscription_picker():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("colon")
            assert await wait_until(pilot, lambda: app.screen.query_one("#filter").has_focus)
            await type_into(pilot, "#filter", "sub")
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "ContextScreen"
                                    and len(app.screen.subscriptions) == 2
                                    and app.screen.query_one("#context-subscription", Select).has_focus)
            assert type(app.screen).__name__ == "ContextScreen"
            select = app.screen.query_one("#context-subscription", Select)
            assert select.has_focus
            await pilot.press("enter", "down", "enter")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "AppsScreen"
                                    and app.subscription_filter == ["0000-mock"])
            assert type(app.screen).__name__ == "AppsScreen"
            assert app.subscription_filter == ["0000-mock"]

    run(scenario)


def test_secret_values_are_blocked_in_read_only_environments():
    async def scenario():
        app = make_app(read_only=["*dev*"])
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("d")
            assert await wait_until(pilot, lambda: isinstance(app.screen, DescribeScreen) and app.screen.data)
            screen = app.screen
            assert isinstance(screen, DescribeScreen) and "dev" in screen.target.env
            await pilot.press("s")
            assert await wait_until(pilot, lambda: any("read-only" in n.text for n in app.notification_history))
            await pilot.pause(0.3)  # settle: give a (wrong) confirmation dialog the chance to open
            assert app.screen is screen, "no confirmation dialog may open in a read-only environment"
            assert screen.secret_values is None
            assert any("read-only" in n.text for n in app.notification_history)
    run(scenario)


def test_log_markers_are_shown_but_never_copied():
    from rich.text import Text

    from acapilot.models import AppInfo
    target = AppInfo("id", "app", "dev", "rg", "sub", "loc", "", "", "", "", "", "")
    screen = LogScreen(target, "rev", "replica", "ctr")
    screen.history.extend([(Text("hello"), "info", "app"), (Text("── MARK ──"), "marker", "app"),
                           (Text("boom"), "error", "app"), (Text("Pulling image"), "info", "system")])
    assert "MARK" not in screen._visible_text() and "hello" in screen._visible_text()
    screen.sources = "system"
    assert screen._visible_text() == "Pulling image" and screen._visible("marker")
    screen.sources = "all"
    screen.errors_only = True
    assert screen._visible("marker") and not screen._visible("info")


# Errors a condition may raise while the screen is still being built (a widget not mounted yet, a row not loaded).
_NOT_READY = (NoMatches, LookupError, AttributeError, TypeError, ValueError)


async def wait_until(pilot, condition, timeout=15.0, step=0.2):
    """Poll instead of a fixed pause: Windows CI runners are much slower than a laptop.

    "Not ready yet" errors are ignored while polling; the final check runs unguarded, so a condition that is
    broken (or still not ready at the deadline) fails with its real error instead of a bare False."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if condition():
                return True
        except _NOT_READY:
            pass
        await pilot.pause(step)
    return bool(condition())


async def type_into(pilot, selector, text, timeout=15.0):
    """Type into an Input only once it exists and has focus, then wait until it holds the text.

    Pressing keys right after opening a box races on slow runners: the keys reach whatever had focus before."""
    def box():
        return pilot.app.screen.query_one(selector)
    assert await wait_until(pilot, lambda: box().display, timeout), f"{selector} never appeared"
    widget = box()
    if not widget.has_focus:
        widget.focus()
    assert await wait_until(pilot, lambda: widget.has_focus, timeout), f"{selector} never got focus"
    expected = widget.value + text
    await pilot.press(*[("space" if c == " " else c) for c in text])
    assert await wait_until(pilot, lambda: widget.value == expected, timeout), (widget.value, expected)
    return widget


def test_logs_show_app_and_system_lines_with_badges():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            def unhealthy_row():
                table = app.screen.query_one("#apps", DataTable)
                return next((i for i in range(table.row_count)
                             if str(table.get_row_at(i)[0]).endswith("UNHEALTHY")), None)
            assert await wait_until(pilot, lambda: unhealthy_row() is not None), "apps never loaded"
            app.screen.query_one("#apps", DataTable).move_cursor(row=unhealthy_row())
            await pilot.press("l")

            def plains():
                return [t.plain for t, _, _ in app.screen.history]

            def complete():
                lines = plains()
                return (any(p.startswith(" App   OUT ") for p in lines)
                        and any(p.startswith(" App   ERR ") for p in lines)
                        and any(p.startswith("System STS ") and "ProbeFailed" in p for p in lines))
            assert await wait_until(pilot, lambda: isinstance(app.screen, LogScreen) and complete())
            screen = app.screen
            assert isinstance(screen, LogScreen)
            lines = plains()
            assert any(p.startswith(" App   OUT ") for p in lines), lines[:10]
            assert any(p.startswith(" App   ERR ") for p in lines), "stderr lines carry ERR"
            assert any(p.startswith("System STS ") and "ProbeFailed" in p for p in lines), lines[:20]
            assert {s for _, _, s in screen.history} == {"app", "system"}
            log = screen.query_one("#log", Log)
            await pilot.press("a")
            assert screen.sources == "app"
            assert await wait_until(pilot, lambda: log.lines and not any(x.startswith("System") for x in log.lines))
            await pilot.press("a")
            assert screen.sources == "system"
            assert await wait_until(pilot, lambda: log.lines and all(x.startswith("System") for x in log.lines))
            await pilot.press("a")
            assert screen.sources == "all"
    run(scenario)


def test_apps_columns_follow_the_width_and_the_config_override():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            assert await wait_until(pilot, lambda: screen.query_one("#apps", DataTable).row_count > 0)
            assert "deployer" in screen._columns and "image" in screen._columns
            await pilot.resize_terminal(120, 40)
            assert await wait_until(pilot, lambda: "image" not in screen._columns)
            assert "deployed" in screen._columns and "deployer" not in screen._columns
            await pilot.resize_terminal(100, 40)
            assert await wait_until(pilot, lambda: "deployed" not in screen._columns)
            assert "env" not in screen._columns and "detail" in screen._columns
            screen.sort_column = "name"
            for _ in range(len(screen._columns) + 1):
                await pilot.press("s")
                assert screen.sort_column in screen._columns
    run(scenario)
    cfg_app = make_app(columns=["status", "name", "replicas", "image", "detail"])

    async def override():
        async with cfg_app.run_test(size=(160, 40)) as pilot:
            screen = cfg_app.screen
            assert await wait_until(pilot, lambda: screen._columns)
            assert screen._columns == ("status", "name", "replicas", "image", "detail")
    asyncio.run(override())


def test_freshness_and_first_load_text():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            assert await wait_until(pilot, lambda: screen._loaded_at and not screen._busy_since)
            screen._loaded_at -= 12
            screen._update_statusbar()
            assert "updated 12s ago" in str(screen.query_one("#statusbar").render())
            screen.all_apps, screen._busy_since = [], 1.0
            assert "Reading apps from Azure... (esc cancels)" in screen._first_load_text()
            screen._cancel_first_load()
            assert screen._busy_since == 0.0 and not screen._first_load_text()
    run(scenario)


def test_esc_goes_back_at_once_and_late_results_are_ignored():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            apps_screen = app.screen
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            detail = app.screen
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: app.screen is apps_screen)
            assert detail.closed
            calls = []
            assert detail.call_ui(calls.append, 1) is None and calls == []
    run(scenario)


def test_view_is_remembered_and_restored(tmp_path):
    path = tmp_path / "view.json"

    async def first():
        app = make_app()
        app.view_state_path = str(path)
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            table = screen.query_one("#apps", DataTable)
            assert await wait_until(pilot, lambda: table.row_count > 1 and screen._view_ready)
            await pilot.press("0")
            await pilot.press("s")
            await pilot.press("v")
            table.move_cursor(row=1)
            await pilot.pause(0)
            wanted = screen._selected_id()
            assert await wait_until(pilot, lambda: path.exists() and viewstate.load(path).get("app_id") == wanted
                                    and viewstate.load(path).get("preview") is False)
            return wanted, screen.sort_column
    wanted, column = asyncio.run(first())
    saved = viewstate.load(path)
    assert saved["sort"] == column and saved["env"] == "" and saved["preview"] is False

    async def second():
        app = make_app()
        app.view_state_path = str(path)
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            assert await wait_until(pilot, lambda: screen._view_ready and screen._selected_id() == wanted)
            assert screen.sort_column == column and screen.show_preview is False and screen.env_choice == ""
    asyncio.run(second())

    async def fresh():
        app = make_app()
        app.config.remember_view = False
        app.view_state_path = str(path)
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            assert await wait_until(pilot, lambda: screen.all_apps)
            assert screen.show_preview is True and screen.sort_column is None
    asyncio.run(fresh())


def test_command_line_env_beats_saved_env(tmp_path):
    path = tmp_path / "view.json"
    viewstate.save({"env": "", "status": "problems"}, path)

    async def scenario():
        app = make_app()
        app.config.env_forced = True
        app.view_state_path = str(path)
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            assert await wait_until(pilot, lambda: screen.all_apps and screen._view_ready)
            assert screen.env_choice == screen.envs[0] or "dev" in screen.env_choice.lower()
            assert screen.status_filter == "problems"
    run(scenario)


def test_notifications_history_dedupe_and_screen():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            app.notification_history.clear()
            for _ in range(3):
                app.notify("same text")
            app.notify("boom", severity="error")
            assert [(e.text, e.count) for e in app.notification_history] == [("same text", 3), ("boom", 1)]
            for i in range(120):
                app.notify(f"unique {i}")
            assert len(app.notification_history) == 100
            await pilot.press("n")
            assert await wait_until(pilot, lambda: isinstance(app.screen, NotificationsScreen))
            table = app.screen.query_one("#notice-table", DataTable)
            assert table.row_count == 100
            await pilot.press("c")
            assert await wait_until(pilot, lambda: not app.notification_history)
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, NotificationsScreen))
    run(scenario)


def test_notify_default_timeouts(monkeypatch):
    seen = []
    from textual.app import App
    monkeypatch.setattr(App, "notify", lambda self, message, **kw: seen.append(kw["timeout"]))
    app = make_app()
    app.notify("a")
    app.notify("b", severity="warning")
    app.notify("c", severity="error")
    app.notify("d", timeout=2)
    assert seen == [4.0, 8.0, 15.0, 2]


def test_replicas_show_when_azure_sends_null_instead_of_empty_lists(monkeypatch):
    """Real Azure answers "initContainers": null; the mock always sent []. The replicas table must still fill."""
    real_revisions = MockAzure.revisions
    real_replicas = MockAzure.replicas

    def revisions(self, app_id):
        out = real_revisions(self, app_id)
        for rev in out:
            template = rev["properties"]["template"]
            template["initContainers"] = None
            template["volumes"] = None
        return out

    def replicas(self, app_id, revision):
        out = real_replicas(self, app_id, revision)
        for rep in out:
            rep["properties"]["runningStateDetails"] = None
        return out
    monkeypatch.setattr(MockAzure, "revisions", revisions)
    monkeypatch.setattr(MockAzure, "replicas", replicas)

    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen) and app.screen.query("#replicas"))
            table = app.screen.query_one("#replicas", DataTable)
            assert await wait_until(pilot, lambda: bool(app.screen.meta) and any(
                replica for (_rev, replica, _container) in app.screen.meta.values()))
            assert "__loading__" not in {key.value for key in table.rows}
    run(scenario)


def test_a_failing_render_is_reported_not_left_on_the_loading_row(monkeypatch):
    def broken(self, results):
        raise RuntimeError("boom")
    monkeypatch.setattr(AppScreen, "_fill", broken)

    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: any("could not show replicas" in e.text
                                                       for e in app.notification_history))
    run(scenario)
