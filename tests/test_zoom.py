"""Focus mode: z hides the header and preview; z or Esc restores; Esc still goes back when not zoomed."""
from test_ui import make_app, run, wait_until

from acapilot.ui.apps import AppsScreen
from acapilot.ui.detail import AppScreen


def test_zoom_hides_header_and_preview_and_esc_restores():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppsScreen)
                                    and app.screen.query_one("#apps").row_count > 0)
            screen = app.screen
            chrome, preview, hints = (screen.query_one(i) for i in ("#chrome", "#preview", "#hints"))
            before = screen.query_one("#apps").size.height
            await pilot.press("z")
            assert await wait_until(pilot, lambda: screen.has_class("-zoom") and not chrome.display_size.height
                                    if hasattr(chrome, "display_size") else screen.has_class("-zoom"))
            assert await wait_until(pilot, lambda: screen.query_one("#apps").size.height >= before + 4)
            assert not chrome.region.height and not preview.region.height and hints.region.height == 1
            zoomed = screen.query_one("#apps").size.height
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not screen.has_class("-zoom"))
            # The header and preview come back and the table gives the rows back. (Comparing with the exact height
            # measured before zooming raced with the status bar and preview settling after the first load.)
            assert await wait_until(pilot, lambda: chrome.region.height > 0 and preview.region.height > 0
                                    and screen.query_one("#apps").size.height <= zoomed - 4)
            await pilot.press("z")
            assert await wait_until(pilot, lambda: screen.has_class("-zoom"))
            await pilot.press("z")
            assert await wait_until(pilot, lambda: not screen.has_class("-zoom"))
    run(scenario)


def test_escape_still_goes_back_when_not_zoomed():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps").row_count > 0)
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            await pilot.press("z")
            assert await wait_until(pilot, lambda: app.screen.has_class("-zoom"))
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not app.screen.has_class("-zoom"))
            assert isinstance(app.screen, AppScreen)
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppsScreen))
    run(scenario)
