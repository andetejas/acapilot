"""Contextual footer, help sections, vim motions and the ':' command line."""
from test_ui import make_app, run, wait_until
from textual.widgets import DataTable, Input

from acapilot.ui import compare, describe, detail, diagnose, insights, logs  # noqa: F401  (register the screens)
from acapilot.ui.apps import AppsScreen
from acapilot.ui.chrome import K9sScreen
from acapilot.ui.detail import AppScreen
from acapilot.ui.diagnose import DiagnoseScreen
from acapilot.ui.modals import HelpScreen


def _all_screens(cls=K9sScreen):
    for sub in cls.__subclasses__():
        yield sub
        yield from _all_screens(sub)


def test_every_screen_shows_at_most_six_hints_and_has_a_help_section():
    titles = {title for title, _ in HelpScreen.SECTIONS}
    screens = set(_all_screens())
    assert AppsScreen in screens and AppScreen in screens
    for cls in screens:
        assert len(cls.HINTS) <= 6, f"{cls.__name__} has {len(cls.HINTS)} hints"
        assert cls.HELP_SECTION in titles, cls.__name__


def test_help_opens_at_the_section_of_the_current_screen():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            await pilot.press("question_mark")
            assert await wait_until(pilot, lambda: isinstance(app.screen, HelpScreen))
            assert app.screen.section == "App detail"
            assert "> App detail" in app.screen._body().plain
    run(scenario)


def test_vim_motions_move_the_table_cursor_but_not_inside_the_search_box():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            table = screen.query_one("#apps", DataTable)
            assert await wait_until(pilot, lambda: table.row_count > 3)
            await pilot.press("home")
            assert await wait_until(pilot, lambda: table.cursor_row == 0)
            await pilot.press("j", "j")
            assert await wait_until(pilot, lambda: table.cursor_row == 2)
            await pilot.press("k")
            assert await wait_until(pilot, lambda: table.cursor_row == 1)
            await pilot.press("G")
            assert await wait_until(pilot, lambda: table.cursor_row == table.row_count - 1)
            await pilot.press("ctrl+u")
            assert await wait_until(pilot, lambda: table.cursor_row < table.row_count - 1)
            await pilot.press("slash", "j", "k")
            box = screen.query_one("#filter", Input)
            assert await wait_until(pilot, lambda: box.value == "jk")
    run(scenario)


def test_command_line_runs_app_verbs_and_completes_with_tab():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen = app.screen
            assert await wait_until(pilot, lambda: screen.query_one("#apps", DataTable).row_count > 0)
            name = sorted(a.name for a in screen.all_apps)[0]
            await pilot.press("colon", *"why ", *name[:3])
            box = screen.query_one("#filter", Input)
            assert await wait_until(pilot, lambda: bool(box._suggestion))
            await pilot.press("tab")
            assert await wait_until(pilot, lambda: box.value.startswith("why ") and len(box.value) > 7)
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, DiagnoseScreen))
    run(scenario)


def test_every_visible_key_of_every_screen_is_in_its_help_section():
    """A key that works but is not in the help (?) is invisible. The footer shows at most six hints, so the help
    section is where every other key has to be listed."""
    from acapilot.ui import apps, audit, modals, revdiff  # noqa: F401  (register the screens)
    from acapilot.ui.chrome import K9sScreen

    names = {"escape": "esc", "slash": "/", "colon": ":", "question_mark": "?", "left_square_bracket": "[",
             "right_square_bracket": "]", "tab": "tab"}

    def subclasses(cls):
        for sub in cls.__subclasses__():
            yield sub
            yield from subclasses(sub)
    sections = {title: {part.strip() for key, _text in rows for part in key.split(" / ")}
                for title, rows in modals.HelpScreen.SECTIONS}
    missing = []
    for cls in set(subclasses(K9sScreen)):
        if not cls.HELP_SECTION:
            continue
        listed = sections[cls.HELP_SECTION]
        for binding in cls.BINDINGS:
            key = names.get(binding.key, binding.key)
            if key in ("esc", "tab", "ctrl+p") or key.isdigit():
                continue                                        # navigation keys are described once, at the top
            if key not in listed:
                missing.append(f"{cls.__name__}: {key}")
    assert not missing, "keys missing from the help screen: " + ", ".join(sorted(missing))
