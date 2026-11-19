"""Start / stop of a whole container app: T key, :start / :stop, guard, confirm, progress and errors."""
from __future__ import annotations

from test_ui import make_app, run, wait_until
from textual.widgets import DataTable

from acapilot.azure import AzureError
from acapilot.ui.apps import AppsScreen
from acapilot.ui.detail import AppScreen
from acapilot.ui.modals import ConfirmScreen

NAME = "demo-web"


def _ready(app) -> bool:
    screen = app.screen
    return (isinstance(screen, AppsScreen) and bool(screen.all_apps)
            and all(a.status != "…" for a in screen.all_apps if a.env == screen.env_choice)
            and screen.query_one("#apps", DataTable).row_count > 0)


def _target(screen):
    return next(a for a in screen.all_apps if a.name == NAME and a.env == screen.env_choice)


def _select(screen, target) -> None:
    table = screen.query_one("#apps", DataTable)
    table.move_cursor(row=table.get_row_index(target.id))


async def _open(app, pilot):
    assert await wait_until(pilot, lambda: _ready(app), timeout=30)
    screen = app.screen
    target = _target(screen)
    _select(screen, target)
    assert await wait_until(pilot, lambda: screen._selected_id() == target.id)
    return screen, target


def test_stop_then_start_with_keys_and_confirm():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _open(app, pilot)
            assert target.status != "STOPPED"
            await pilot.press("T")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            text = app.screen.message
            assert NAME in text and target.env in text and "all replicas go to zero" in text
            assert "PRODUCTION" not in text
            await pilot.press("y")
            assert await wait_until(pilot, lambda: target.restart_state == "stopped", timeout=30)
            assert target.status == "STOPPED"
            assert app.az.rows[[r["name"] for r in app.az.rows].index(NAME)]["running"] == "Stopped"
            # the row now offers Start
            await pilot.press("T")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert "Start app" in app.screen.message and "Start:" in app.screen.message
            await pilot.press("y")
            assert await wait_until(pilot, lambda: target.restart_state == "started", timeout=30)
            assert target.status != "STOPPED" and target.running == "Running"
    run(scenario)


def test_confirm_can_be_cancelled():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _open(app, pilot)
            await pilot.press("T")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            await pilot.press("n")
            assert await wait_until(pilot, lambda: app.screen is screen)
            assert target.restart_state == "" and target.status != "STOPPED"
    run(scenario)


def test_read_only_environment_is_blocked():
    async def scenario():
        app = make_app(read_only=["*"])
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _open(app, pilot)
            await pilot.press("T")
            await pilot.pause(0.3)  # settle: a confirm dialog must NOT open in a read-only environment
            assert app.screen is screen, "no confirm dialog in a read-only environment"
            assert target.restart_state == ""
            assert any("read-only" in str(n.message) and "stopping" in str(n.message) for n in app._notifications)
    run(scenario)


def test_stopped_row_shows_start_prompt():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _open(app, pilot)
            target.status = "STOPPED"
            await pilot.press("T")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert app.screen.message.startswith("Start app")
    run(scenario)


def test_stop_command_by_name():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _open(app, pilot)
            await pilot.press("colon", *f"stop {NAME}", "enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert NAME in app.screen.message
            await pilot.press("y")
            assert await wait_until(pilot, lambda: target.restart_state == "stopped", timeout=30)
    run(scenario)


def test_stop_error_is_shown_and_row_marked_failed(monkeypatch):
    async def scenario():
        app = make_app()

        def boom(app_id):
            raise AzureError("403 Forbidden: AuthorizationFailed")
        monkeypatch.setattr(app.az, "stop_app", boom)
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _open(app, pilot)
            await pilot.press("T")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            await pilot.press("y")
            assert await wait_until(pilot, lambda: target.restart_state == "failed", timeout=30)
            assert "stop failed" in target.restart_message and "Contributor" in target.restart_message
            assert target.status != "STOPPED"
            assert await wait_until(pilot, lambda: any("Contributor" in str(n.message) for n in app._notifications))
    run(scenario)


def test_detail_screen_stops_and_starts():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _open(app, pilot)
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            await pilot.press("T")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            await pilot.press("y")
            assert await wait_until(pilot, lambda: target.restart_state == "stopped", timeout=30)
            assert target.status == "STOPPED"
    run(scenario)
