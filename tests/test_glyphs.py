"""Safe glyph mode: nothing on screen should be a character Windows console fonts draw as a box."""
import asyncio
import re

from rich.cells import cell_len

from acapilot import glyphs, insights
from acapilot.config import CHOICES, Config
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot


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

    async def scenario():
        app = Acapilot(MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config(glyphs="safe"))
        async with app.run_test(size=(180, 46)) as pilot:
            await pilot.pause(2.0)
            grab(app, "apps")
            for key, where in (("g", "subscriptions"), ("f", "filters"), ("m", "metrics"), ("enter", "detail"),
                               ("d", "describe"), ("w", "why"), ("c", "compare"), ("question_mark", "help")):
                await pilot.press(key)
                await pilot.pause(1.2)
                grab(app, where)
                await pilot.press("escape")
                await pilot.pause(0.4)
    asyncio.run(scenario())
    assert not seen, {f"U+{ord(ch):04X} {ch}": where for ch, where in seen.items()}
