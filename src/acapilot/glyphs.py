"""Characters that every Windows console font can draw.

Consolas and Lucida Console (the usual fonts in the Windows console and on Azure Virtual Desktop) have no
fractional blocks (▁▂▃▅▆▇, ▔, ▊…), check marks or warning signs; those show as boxes with a question mark. Textual
uses some of them itself: button and input edges, scroll bar ends.

In "safe" mode acapilot swaps every such character for a look-alike from the Windows console set (WGL4) or plain
ASCII, at the one place where text leaves for the terminal (the driver's write). Each replacement is one cell wide,
like the original, so nothing shifts. Charts switch to shade blocks (░▒▓█) so they keep four distinct levels.

Setting: `glyphs = "auto" | "unicode" | "safe"` in the config file, or `--glyphs`. Auto is safe on Windows and
full Unicode elsewhere.
"""
from __future__ import annotations

import os

CHOICES = ("auto", "unicode", "safe")
SPARK_UNICODE = "▁▂▃▄▅▆▇█"
SPARK_SAFE = "░▒▓█"

SAFE_MAP = str.maketrans({
    # thin bars from Textual's "tall" borders (buttons, inputs) and scroll bar ends
    "▁": " ", "▂": " ", "▃": " ", "▔": " ", "▕": " ", "▏": " ", "▎": " ", "▍": " ",
    "▅": "█", "▆": "█", "▇": "█", "▉": "█", "▊": "▌", "▋": "▌",
    "▘": "▀", "▝": "▀", "▖": "▄", "▗": "▄", "▛": "█", "▜": "█", "▙": "█", "▟": "█",
    # rounded and heavy box corners and lines
    "╭": "┌", "╮": "┐", "╰": "└", "╯": "┘", "━": "─", "┃": "│", "┏": "┌", "┓": "┐", "┗": "└", "┛": "┘",
    "┣": "├", "┫": "┤", "┳": "┬", "┻": "┴", "╋": "┼", "╍": "─", "╏": "│", "╌": "─", "╎": "│",
    "╸": "─", "╺": "─", "╴": "─", "╶": "─", "╹": "│", "╻": "│", "╵": "│", "╷": "│",
    # symbols
    "✔": "√", "✓": "√", "✖": "x", "✗": "x", "✘": "x", "⚠": "!", "☁": "*", "◌": "○", "◆": "♦",
    "↳": "└", "▾": "▼", "▴": "▲", "◀": "◄", "▶": "►", "⏵": "►", "⏴": "◄", "❯": ">", "❮": "<",
    "⣾": "*", "⣽": "*", "⣻": "*", "⢿": "*", "⡿": "*", "⣟": "*", "⣯": "*", "⣷": "*",
})

# What Consolas and Lucida Console can draw: the console code pages plus the WGL4 symbols they cover.
CONSOLE_EXTRA = set("♦♥♠♣○●■□►◄▲▼↑↓←→↔↕√≈≠≤≥‾")


def drawable(ch: str) -> bool:
    if ord(ch) < 128 or ch in CONSOLE_EXTRA:
        return True
    for codepage in ("cp437", "cp1252"):
        try:
            ch.encode(codepage)
            return True
        except UnicodeEncodeError:
            pass
    return False


_mode = "unicode"


def resolve(setting: str | None, platform: str | None = None) -> str:
    """'auto' -> 'safe' on Windows, 'unicode' elsewhere; anything unknown counts as auto."""
    setting = (setting or "auto").lower()
    if setting in ("unicode", "safe"):
        return setting
    return "safe" if (platform or os.name) == "nt" else "unicode"


def configure(setting: str | None, platform: str | None = None) -> str:
    global _mode
    _mode = resolve(setting, platform)
    return _mode


def mode() -> str:
    return _mode


def safe() -> bool:
    return _mode == "safe"


def spark_bars() -> str:
    return SPARK_SAFE if safe() else SPARK_UNICODE


def text(value: str) -> str:
    """The value as it will be drawn: unchanged in unicode mode, look-alikes in safe mode."""
    return value.translate(SAFE_MAP) if safe() else value


def safe_driver(base):
    """A subclass of a Textual driver class that writes look-alikes for characters console fonts lack."""
    class SafeGlyphDriver(base):
        def write(self, data: str) -> None:
            super().write(data.translate(SAFE_MAP))
    SafeGlyphDriver.__name__ = f"SafeGlyph{base.__name__}"
    return SafeGlyphDriver
