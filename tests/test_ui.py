"""End-to-end smoke tests driving the real UI against mock Azure data."""
import asyncio

from textual.widgets import DataTable, Log, Select, TabbedContent

from acapilot.config import Config
from acapilot.constants import PENDING
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.describe import DescribeScreen
from acapilot.ui.detail import AppScreen
from acapilot.ui.logs import LogScreen


def run(coro):
    return asyncio.run(coro())


def make_app(**kw):
    cfg = Config(**kw) if kw else Config()
    return Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=cfg)


def test_app_list_loads_and_filters():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(2.0)
            screen = app.screen
            table = screen.query_one("#apps", DataTable)
            assert table.row_count > 0
            assert all(a.status != PENDING for a in screen.all_apps if a.env == screen.env_choice)
            # environment jumps
            await pilot.press("0")
            await pilot.pause(0.5)
            assert screen.env_choice == ""
            await pilot.press("1")
            await pilot.pause(0.5)
            assert screen.env_choice == screen.envs[0]
            # problems filter never shows healthy apps
            await pilot.press("p")
            await pilot.pause(0.5)
            assert all(a.status not in ("UP", "IDLE", PENDING) for a in screen._visible())
            await pilot.press("p")
            await pilot.pause(0.3)
    run(scenario)


def test_detail_screen_opens_with_all_revisions():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(2.0)
            await pilot.press("enter")
            await pilot.pause(0.3)
            table = app.screen.query_one("#replicas", DataTable)
            assert table.row_count >= 1  # a loading row appears immediately, never blank
            await pilot.pause(2.0)
            assert isinstance(app.screen, AppScreen)
            assert app.screen.show_all
            assert table.row_count >= 1
            await pilot.press("a")
            await pilot.pause(2.0)
            assert not app.screen.show_all
    run(scenario)


def test_describe_tabs_and_secret_masking():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(2.0)
            await pilot.press("d")
            await pilot.pause(1.5)
            screen = app.screen
            assert isinstance(screen, DescribeScreen)
            await pilot.press("4")
            await pilot.pause(0.4)
            envs = screen.query_one("#envs", DataTable)
            values = [str(envs.get_row_at(i)[2]) for i in range(envs.row_count)]
            assert any("•" in v for v in values), "secret env vars must start masked"
            await pilot.press("s")
            await pilot.pause(0.3)
            await pilot.press("y")  # confirm dialog
            await pilot.pause(1.0)
            values = [str(envs.get_row_at(i)[2]) for i in range(envs.row_count)]
            assert not any("•" in v for v in values), "values should be visible after confirming"
            await pilot.press("7")
            await pilot.pause(0.4)
            assert screen.query_one("#tabs", TabbedContent).active == "json"
    run(scenario)


def test_logs_are_coloured_and_copyable():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(2.0)
            await pilot.press("l")
            await pilot.pause(2.5)
            screen = app.screen
            assert isinstance(screen, LogScreen)
            assert screen.query_one("#log", Log).line_count > 0
            assert screen.n_err > 0, "the mock stream contains errors"
            theme = app.get_theme("k9s")
            assert theme.variables["screen-selection-foreground"] == "#ffffff"
            assert theme.variables["screen-selection-background"] == "#264f78"
            await pilot.press("y")
            await pilot.pause(0.3)
            assert app._clipboard
            await pilot.press("e")
            await pilot.pause(0.3)
            assert screen.errors_only
    run(scenario)


def test_read_only_environment_blocks_writes():
    async def scenario():
        app = make_app(read_only=["*"])
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(1.5)
            assert app.is_read_only("demo-aca-dev")
            assert not app.guard("demo-aca-dev", "restarting")
            await pilot.press("enter")
            await pilot.pause(2.0)
            await pilot.press("R")  # restart must not open a confirmation dialog
            await pilot.pause(0.5)
            assert isinstance(app.screen, AppScreen)
    run(scenario)


def test_app_list_restart_is_confirmed_and_tracks_mock_revision():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(2.0)
            screen = app.screen
            target = screen._selected()
            revision = target.primary_revision()
            await pilot.press("R")
            await pilot.pause(0.2)
            assert type(app.screen).__name__ == "ConfirmScreen"
            await pilot.press("y")
            await pilot.pause(1.0)
            assert target.restart_state == "restarting"
            assert app.az.restart_generation[(target.id, revision)] == 1
            assert "restart accepted" in target.restart_message
    run(scenario)


def test_help_screen_opens_and_closes():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(1.5)
            await pilot.press("question_mark")
            await pilot.pause(0.4)
            assert type(app.screen).__name__ == "HelpScreen"
            await pilot.press("escape")
            await pilot.pause(0.3)
            assert type(app.screen).__name__ == "AppsScreen"
    run(scenario)


def test_context_picker_and_auth_shortcuts_are_visible():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(1.5)
            await pilot.press("g")
            await pilot.pause(1.0)
            assert type(app.screen).__name__ == "ContextScreen"
            assert len(app.screen.subscriptions) == 2
            await pilot.click("#subscription-search")
            await pilot.press(*list("0000"))
            await pilot.pause(0.2)
            labels = [str(option[0]) for option in app.screen.query_one("#context-subscription", Select)._options]
            assert any("0000-mock" in label for label in labels)
            assert not any("0001-mock" in label for label in labels)
            await pilot.press("escape")
            await pilot.pause(0.2)
            assert type(app.screen).__name__ == "AppsScreen"
            await pilot.press("L")
            await pilot.pause(0.2)
            assert app._notifications
            await pilot.press("K")
            await pilot.pause(0.2)
            assert app._notifications
    run(scenario)


def test_sub_command_opens_keyboard_subscription_picker():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(1.5)
            await pilot.press("colon")
            await pilot.press(*list("sub"))
            await pilot.press("enter")
            await pilot.pause(0.8)
            assert type(app.screen).__name__ == "ContextScreen"
            select = app.screen.query_one("#context-subscription", Select)
            assert select.has_focus
            await pilot.press("enter", "down", "enter")
            await pilot.pause(0.4)
            assert type(app.screen).__name__ == "AppsScreen"
            assert app.subscription_filter == ["0000-mock"]

    run(scenario)


def test_secret_values_are_blocked_in_read_only_environments():
    async def scenario():
        app = make_app(read_only=["*dev*"])
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(2.0)
            await pilot.press("d")
            await pilot.pause(1.5)
            screen = app.screen
            assert isinstance(screen, DescribeScreen) and "dev" in screen.target.env
            await pilot.press("s")
            await pilot.pause(0.4)
            assert app.screen is screen, "no confirmation dialog may open in a read-only environment"
            assert screen.secret_values is None
            assert any("read-only" in n.message for n in app._notifications)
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


async def wait_until(pilot, condition, timeout=15.0, step=0.2):
    """Poll instead of a fixed pause: Windows CI runners are much slower than a laptop."""
    waited = 0.0
    while waited < timeout:
        try:
            if condition():
                return True
        except Exception:
            pass
        await pilot.pause(step)
        waited += step
    return bool(condition())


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
            await wait_until(pilot, lambda: isinstance(app.screen, LogScreen) and complete())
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
