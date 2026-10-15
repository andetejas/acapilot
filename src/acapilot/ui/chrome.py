"""k9s-style chrome: info block, key hints, logo, framed body, breadcrumbs."""
from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.screen import Screen
from textual.widgets import Static

from ..branding import (
    C_ACTION,
    C_ALERT,
    C_BG,
    C_BORDER,
    C_KEY,
    C_LABEL,
    C_OK,
    C_SCOPE,
    C_VALUE,
    LOGO_INNER,
    LOGO_MARK,
    LOGO_SUBTITLE,
    LOGO_TITLE,
    LOGO_WORDMARK,
    logo_box,
)
from ..util import clip, now_ist


class Pet(Static):
    """Small status companion that walks inside the right-hand logo column."""

    DEFAULT_CSS = f"""
    Pet {{
        width: 14;
        height: 3;
        background: {C_BG};
        content-align: left middle;
    }}
    """

    _STATES = {
        "idle": ([("o", "^"), ("o", "^"), ("-", "^")], C_KEY),
        "working": ([("o", "~"), ("O", "-")], C_LABEL),
        "success": ([("^", "w"), ("^", "♥")], C_OK),
        "error": ([("x", "~"), ("x", "n")], C_ALERT),
    }
    _CAT = r""" /\_/\
( {e}.{e} )
 > {m} <"""

    def on_mount(self) -> None:
        self.state = "idle"
        self._frame = 0
        self._x = 0
        self._direction = 1
        self._return_timer = None
        self.set_interval(0.25, self._tick)

    def _tick(self) -> None:
        if self.screen is not self.app.screen:
            return  # the pet on a screen underneath is not visible; don't redraw it
        frames, color = self._STATES[self.state]
        eyes, mouth = frames[self._frame % len(frames)]
        self._frame += 1

        span = max(0, self.size.width - 7)
        if self.state == "idle":
            self._x += self._direction
            if self._x <= 0 or self._x >= span:
                self._direction *= -1
            self._x = max(0, min(self._x, span))

        pad = " " * self._x
        art = "\n".join(pad + line for line in self._CAT.format(e=eyes, m=mouth).splitlines())
        self.update(Text(art, style=color))

    def react(self, state: str, hold: float = 3.0) -> None:
        if state not in self._STATES:
            return
        self.state, self._frame = state, 0
        if self._return_timer:
            self._return_timer.stop()
        if state != "idle":
            self._return_timer = self.set_timer(hold, lambda: self.react("idle"))


HEADER_LINES = 4  # the compact header: info rows, logo and pet all fit in four lines


def render_info(rows: list[tuple[str, str, str]], width: int = 100) -> Text:
    """Label/value rows in up to two columns, filled top to bottom, so eight rows take four lines."""
    columns = 2 if len(rows) > HEADER_LINES else 1
    per_column = -(-len(rows) // columns)
    col_width = max(30, width // columns)
    label_width = max((len(label) for label, _, _ in rows), default=10) + 2
    value_width = max(12, col_width - label_width - 1)
    lines = [Text() for _ in range(per_column)]
    for index, (label, value, style) in enumerate(rows):
        line = lines[index % per_column]
        cell = Text()
        cell.append(f"{label + ':':<{label_width}}", style=C_LABEL)
        cell.append(clip(value, value_width), style=style or f"bold {C_VALUE}")
        if index // per_column < columns - 1:
            cell.pad_right(col_width - cell.cell_len)
        line.append_text(cell)
    return Text("\n").join(lines)


def render_hints(hints: tuple[tuple[str, str], ...], width: int = 1000) -> Text:
    """One line of <key> action pairs; pairs that don't fit are left to the help screen, which `?` opens."""
    t = Text()
    tail = Text.assemble(("<?>", f"bold {C_KEY}"), (" All keys", C_ACTION))
    if width < tail.cell_len:
        return Text("<?>" if width >= 3 else "")
    for index, (key, action) in enumerate(hints):
        if index >= 7:
            break
        pair = Text.assemble((f"<{key}>", f"bold {C_KEY}"), (f" {action}  ", C_ACTION))
        if t.cell_len + pair.cell_len + tail.cell_len > width:
            break
        t.append_text(pair)
    t.append_text(tail)
    return t


class AnimatedBranding(Static):
    """One short startup flourish, then a stable identity for the rest of the session."""

    def on_mount(self) -> None:
        app = self.app
        if getattr(app, "_branding_played", False):
            self.update(render_logo(app.alert))
            return
        app._branding_played = True
        self._frame = 0
        self._animation = self.set_interval(0.2, self._tick)
        self.set_timer(1.6, self._finish)
        self._tick()

    def _tick(self) -> None:
        self._frame += 1
        if self._frame < 3:
            title = LOGO_TITLE if self._frame > 1 else "A C A P I L O T"
            self.update(Text(logo_box([title, LOGO_SUBTITLE if self._frame > 1 else "────────►  ◄────────"]),
                             style=f"bold {C_LABEL}"))
        else:
            self.update(render_logo(self.app.alert))

    def _finish(self) -> None:
        self._animation.stop()   # the flourish plays once; before, this timer redrew the logo 5x a second forever
        self.update(render_logo(self.app.alert))


def render_logo(alert: bool) -> Text:
    border_color = C_ALERT if alert else C_BORDER
    subtitle_color = C_ALERT if alert else C_LABEL
    title = Text.assemble((LOGO_MARK, f"bold {C_KEY}"), (f"  {LOGO_WORDMARK}", f"bold {C_VALUE}"))
    subtitle = Text(LOGO_SUBTITLE, style=f"bold {subtitle_color}")
    lines = (title, subtitle)

    result = Text("  ╭" + "─" * LOGO_INNER + "╮", style=f"bold {border_color}")
    for line in lines:
        padding = max(LOGO_INNER - line.cell_len, 0)
        left = padding // 2
        right = padding - left
        result.append("\n  │", style=f"bold {border_color}")
        result.append(" " * left)
        result.append_text(line)
        result.append(" " * right)
        result.append("│", style=f"bold {border_color}")
    result.append("\n  ╰" + "─" * LOGO_INNER + "╯", style=f"bold {border_color}")
    return result


class Footer(Static):
    """One compact footer: key hints on the left, breadcrumb and IST clock on the right."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._crumbs: list[str] = []
        self._hints: tuple[tuple[str, str], ...] = ()

    def on_mount(self) -> None:
        self.set_interval(1.0, self._draw)
        self._draw()

    def on_resize(self) -> None:
        self._draw()

    def set_crumbs(self, crumbs: list[str]) -> None:
        self._crumbs = list(crumbs)
        self._draw()

    def set_hints(self, hints: tuple[tuple[str, str], ...]) -> None:
        self._hints = hints
        self._draw()

    def _draw(self) -> None:
        if self.screen is not self.app.screen:
            return
        crumbs = Text()
        for i, crumb in enumerate(self._crumbs):
            last = i == len(self._crumbs) - 1
            crumbs.append(f" <{crumb}> ", style=f"bold black on {C_LABEL if last else C_BORDER}")
            crumbs.append(" ")
        clock = f"{now_ist():%d %b %Y  %H:%M:%S} IST"
        width = max(1, self.size.width - 2)
        crumb_width = min(crumbs.cell_len, max(0, (width - len(clock) - 4) // 2))
        crumbs.truncate(crumb_width, overflow="ellipsis")
        hint_width = max(0, width - crumbs.cell_len - len(clock) - 3)
        hints = render_hints(self._hints, hint_width)
        t = Text()
        t.append_text(hints)
        gap = max(0, width - hints.cell_len - crumbs.cell_len - len(clock))
        t.append(" " * gap)
        t.append_text(crumbs)
        t.append(clock, style=f"bold {C_LABEL}")
        self.update(t)


class K9sScreen(Screen):
    """Shared chrome: info block, key hints, logo, framed body, breadcrumbs."""

    HINTS: tuple[tuple[str, str], ...] = ()
    CRUMBS: list[str] = []

    def chrome(self) -> ComposeResult:
        with Horizontal(id="chrome"):
            yield Static(id="hdr-info")
            with Horizontal(id="hdr-side"):
                yield Pet()
                yield AnimatedBranding(render_logo(False), id="hdr-logo")

    def footer(self) -> ComposeResult:
        """Key hints, breadcrumbs and the IST clock share one line."""
        yield Footer(id="hints")

    def info_rows(self) -> list[tuple[str, str, str]]:
        return []

    def refresh_chrome(self) -> None:
        try:
            info = self.query_one("#hdr-info", Static)
            info.update(render_info(self.info_rows(), info.size.width or 100))
            hints = self.query_one("#hints", Footer)
            hints.set_hints(self.HINTS)
            self.query_one("#hdr-logo", Static).update(render_logo(self.app.alert))
        except Exception:
            pass

    def on_resize(self) -> None:
        self.refresh_chrome()

    def set_frame(self, kind: str, scope: str = "", count: int | None = None) -> None:
        title = Text(f" {kind}", style=f"bold {C_LABEL}")
        if scope:
            title.append("(", style=C_BORDER)
            title.append(scope, style=f"bold {C_SCOPE}")
            title.append(")", style=C_BORDER)
        if count is not None:
            title.append(f"[{count}]", style=f"bold {C_VALUE}")
        title.append(" ")
        try:
            self.query_one("#frame").border_title = title
        except Exception:
            pass

    def set_crumbs(self, crumbs: list[str]) -> None:
        try:
            self.query_one(Footer).set_crumbs(crumbs)
        except Exception:
            pass

    def on_screen_resume(self) -> None:
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
