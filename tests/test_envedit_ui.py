"""Editing environment variables in Describe -> Env vars, against the mock."""
from test_ui import make_app, run, wait_until
from textual.widgets import DataTable, Input

from acapilot.ui.describe import DescribeScreen
from acapilot.ui.modals import ConfirmScreen, EnvEditScreen


async def open_env(app, pilot):
    assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
    await pilot.press("d")
    assert await wait_until(pilot, lambda: isinstance(app.screen, DescribeScreen) and app.screen.data is not None)
    screen = app.screen
    await pilot.press("4")
    envs = screen.query_one("#envs", DataTable)
    assert await wait_until(pilot, lambda: envs.row_count > 1)
    return screen, envs


def editing(app):
    """The edit dialog is open and has focus, so Enter reaches it."""
    return isinstance(app.screen, EnvEditScreen) and app.screen.focused is not None


def rows(envs):
    return {str(envs.get_row_at(i)[1]): str(envs.get_row_at(i)[2]) for i in range(envs.row_count)}


def select(envs, name):
    envs.move_cursor(row=next(i for i in range(envs.row_count) if str(envs.get_row_at(i)[1]) == name))


async def edit_value(app, pilot, screen, envs, name, value):
    select(envs, name)
    await pilot.press("e")
    assert await wait_until(pilot, lambda: editing(app))
    field = app.screen.query_one("#env-value", Input)
    field.value = value
    await pilot.press("enter")


async def confirm(app, pilot, screen):
    assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    await pilot.press("y")
    assert await wait_until(pilot, lambda: app.screen is screen)


def saved(app):
    return any("Saved. New revision" in n.text for n in app.notification_history)


def test_edit_value_shows_in_table_after_save():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            assert ("e", "Edit env") in screen.HINTS and len(screen.HINTS) <= 6
            await edit_value(app, pilot, screen, envs, "SERVER_PORT", "9090")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            text = app.screen.message
            assert "SERVER_PORT" in text and "8080" in text and "9090" in text
            assert "Azure creates a new revision" in text
            assert "PRODUCTION" not in text
            await pilot.press("y")
            assert await wait_until(pilot, lambda: saved(app))
            assert await wait_until(pilot, lambda: rows(envs).get("SERVER_PORT") == "9090")
            assert rows(envs)["SERVER_PORT"] == "9090"
            assert screen.prev_env is not None
    run(scenario)


def test_add_variable():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            await pilot.press("a")
            assert await wait_until(pilot, lambda: editing(app))
            modal = app.screen
            modal.query_one("#env-name", Input).value = "NEW_FLAG"
            modal.query_one("#env-value", Input).value = "on"
            await pilot.press("enter")  # focus is on the name box: moves to value
            modal.query_one("#env-value", Input).focus()
            await pilot.press("enter")
            await confirm(app, pilot, screen)
            assert await wait_until(pilot, lambda: rows(envs).get("NEW_FLAG") == "on")
    run(scenario)


def test_secret_reference_rows_are_never_edited():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            select(envs, "DB_PASSWORD")
            await pilot.press("e")
            assert await wait_until(pilot, lambda: any("secret" in n.text for n in app.notification_history))
            assert app.screen is screen
    run(scenario)


def test_read_only_environment_blocks_env_edits():
    async def scenario():
        app = make_app(read_only=["*dev*"])
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            select(envs, "SERVER_PORT")
            await pilot.press("e")
            assert await wait_until(pilot, lambda: any("read-only" in n.text for n in app.notification_history))
            await pilot.press("a")
            await pilot.pause(0.2)  # settle: the add dialog must NOT open in a read-only environment
            assert app.screen is screen
    run(scenario)


def test_validation_error_stays_on_the_modal():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            await pilot.press("a")
            assert await wait_until(pilot, lambda: editing(app))
            modal = app.screen
            modal.query_one("#env-name", Input).value = "1bad name"
            modal.query_one("#env-value", Input).focus()
            await pilot.press("enter")
            err = modal.query_one("#env-error")
            assert await wait_until(pilot, lambda: "Name may use" in str(err.render()))
            assert app.screen is modal
            modal.query_one("#env-name", Input).value = "TOKEN_X"
            modal.query_one("#env-value", Input).value = "abc"
            assert await wait_until(pilot, lambda: "secret reference" in str(modal.query_one("#env-warning").render()))
    run(scenario)


def test_ctrl_z_reverts_the_last_change_once():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            before = rows(envs)["SERVER_PORT"]
            await edit_value(app, pilot, screen, envs, "SERVER_PORT", "9090")
            await confirm(app, pilot, screen)
            assert await wait_until(pilot, lambda: rows(envs).get("SERVER_PORT") == "9090")
            await pilot.press("ctrl+z")
            await confirm(app, pilot, screen)
            assert await wait_until(pilot, lambda: rows(envs).get("SERVER_PORT") == before)
            assert await wait_until(pilot, lambda: screen.prev_env is None)
    run(scenario)


def test_concurrent_change_is_detected_and_reviewed_again():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, envs = await open_env(app, pilot)
            az = app.az
            real_app, state = az.app, {"armed": True}

            def racing_app(app_id):
                if state["armed"]:
                    state["armed"] = False
                    current = real_app(app_id)
                    ctr = current["properties"]["template"]["containers"][0]
                    az.set_env(app_id, ctr["name"], list(ctr["env"]) + [{"name": "OTHER_TEAM", "value": "x"}])
                return real_app(app_id)
            await edit_value(app, pilot, screen, envs, "SERVER_PORT", "9090")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            az.app = racing_app
            await pilot.press("y")
            assert await wait_until(pilot, lambda: any("Changed in Azure meanwhile - reloaded" in n.text
                                                       for n in app.notification_history))
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert not saved(app), "nothing may be applied before the second review"
            await pilot.press("y")
            assert await wait_until(pilot, lambda: saved(app))
            assert await wait_until(pilot, lambda: rows(envs).get("SERVER_PORT") == "9090")
            assert rows(envs)["OTHER_TEAM"] == "x", "the concurrent change must survive"
    run(scenario)
