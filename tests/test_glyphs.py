"""Safe glyph mode: nothing on screen should be a character Windows console fonts draw as a box."""
import asyncio
import re

from rich.cells import cell_len
from test_ui import wait_until
from textual.widgets import DataTable

from acapilot import glyphs, insights
from acapilot.config import CHOICES, Config
from acapilot.constants import PENDING
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.compare import CompareScreen, PickAppScreen
from acapilot.ui.describe import DescribeScreen
from acapilot.ui.detail import AppScreen
from acapilot.ui.diagnose import DiagnoseScreen
from acapilot.ui.insights import InsightsScreen
from acapilot.ui.modals import ContextScreen, FilterScreen, HelpScreen


def test_auto_is_safe_on_windows_only():
    assert glyphs.resolve("auto", "nt") == "safe" and glyphs.resolve("auto", "posix") == "unicode"
    assert glyphs.resolve("unicode", "nt") == "unicode" and glyphs.resolve("safe", "posix") == "safe"
    assert glyphs.resolve("nonsense", "nt") == "safe" and CHOICES["glyphs"] == glyphs.CHOICES


def test_every_replacement_is_drawable_and_keeps_its_width():
    for code, replacement in glyphs.SAFE_MAP.items():
        assert glyphs.drawable(replacement), (chr(code), replacement)
        assert cell_len(chr(code)) == cell_len(replacement), chr(code)
    assert not glyphs.drawable("▁") and glyphs.drawable("░") and glyphs.drawable("┌")


def test_sparklines_use_shades_in_safe_mode():
    glyphs.configure("safe")
    assert insights.sparkline([0, 1, 2, 3]) == "░▒▓█"
    assert insights.sparkline([0, 0]) == "░░" and insights.sparkline([5, None, 5]) == "▒ ▒"
    glyphs.configure("unicode")
    assert insights.sparkline([0, 1, 2, 3, 4, 5, 6, 7]) == "▁▂▃▄▅▆▇█"


def test_the_safe_driver_translates_what_it_writes():
    written = []

    class Plain:
        def write(self, data):
            written.append(data)
    glyphs.safe_driver(Plain)().write("\x1b[1m╭─✔ ▁▔▊ ok\x1b[0m")
    assert written == ["\x1b[1m┌─√   ▌ ok\x1b[0m"]


def test_the_app_uses_the_safe_driver_only_in_safe_mode():
    safe = Acapilot(MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config(glyphs="safe"))
    assert safe.driver_class.__name__.startswith("SafeGlyph")
    full = Acapilot(MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config(glyphs="unicode"))
    assert not full.driver_class.__name__.startswith("SafeGlyph")


def test_main_screens_draw_only_console_characters_in_safe_mode():
    seen: dict[str, str] = {}

    def grab(app, where):
        text = glyphs.text(re.sub(r"<[^>]*>", "", app.export_screenshot()))
        for ch in set(text):
            if not glyphs.drawable(ch):
                seen.setdefault(ch, where)

    def list_loaded(screen):
        table = screen.query_one("#apps", DataTable)
        return (table.row_count == 18 and screen._loaded_at and not screen._busy_since and screen.pending == 0
                and all(str(table.get_row_at(i)[0]).split()[-1] != PENDING for i in range(table.row_count)))

    def replicas_read(s):
        return not any(key.value == "__loading__" for key in s.query_one("#replicas", DataTable).rows)

    ready = {  # each screen with the data it shows read, so its characters are on screen
        "subscriptions": lambda s: isinstance(s, ContextScreen),
        "filters": lambda s: isinstance(s, FilterScreen),
        "metrics": lambda s: isinstance(s, InsightsScreen) and s._activity_loaded,
        "detail": lambda s: isinstance(s, AppScreen) and replicas_read(s),
        "describe": lambda s: isinstance(s, DescribeScreen) and s.data is not None,
        "why": lambda s: isinstance(s, DiagnoseScreen) and bool(s.checked)
        and (s.detectors is not None or bool(s.detector_error)),
        "compare": lambda s: isinstance(s, PickAppScreen) or (isinstance(s, CompareScreen) and (s.rows or s.error)),
        "help": lambda s: isinstance(s, HelpScreen),
    }

    async def scenario():
        app = Acapilot(MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config(glyphs="safe"))
        async with app.run_test(size=(180, 46)) as pilot:
            assert await wait_until(pilot, lambda: list_loaded(app.screen)), "apps never fully loaded"
            apps_screen = app.screen
            grab(app, "apps")
            for key, where in (("g", "subscriptions"), ("f", "filters"), ("m", "metrics"), ("enter", "detail"),
                               ("d", "describe"), ("w", "why"), ("c", "compare"), ("question_mark", "help")):
                await pilot.press(key)
                assert await wait_until(pilot, lambda where=where: ready[where](app.screen)), f"{where} never loaded"
                grab(app, where)
                await pilot.press("escape")
                assert await wait_until(pilot, lambda: app.screen is apps_screen), f"{where} did not close"
    asyncio.run(scenario())
    assert not seen, {f"U+{ord(ch):04X} {ch}": where for ch, where in seen.items()}
