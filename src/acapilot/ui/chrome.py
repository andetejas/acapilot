"""k9s-style chrome: info block, key hints, logo, framed body, breadcrumbs."""
from __future__ import annotations

import os

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, ScrollableContainer
from textual.screen import Screen
from textual.suggester import Suggester
from textual.widgets import DataTable, Input, Log, RichLog, Static, TextArea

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
from .commands import complete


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
        if not os.environ.get("ACAPILOT_STATIC"):   # static mode (snapshot tests): no animation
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


MAX_HINTS = 6  # a footer shows at most six key pairs; the rest is behind <?>


def render_hints(hints: tuple[tuple[str, str], ...], width: int = 1000) -> Text:
    """One line of <key> action pairs; pairs that don't fit are left to the help screen, which `?` opens."""
    t = Text()
    tail = Text.assemble(("<?>", f"bold {C_KEY}"), (" More", C_ACTION))
    if width < tail.cell_len:
        return Text("<?>" if width >= 3 else "")
    for index, (key, action) in enumerate(hints):
        if index >= MAX_HINTS:
            break
        pair = Text.assemble((f"<{key}>", f"bold {C_KEY}"), (f" {action}  ", C_ACTION))
        if t.cell_len + pair.cell_len + tail.cell_len > width:
            break
        t.append_text(pair)
    t.append_text(tail)
    return t


class CommandSuggester(Suggester):
    """Tab completion for the ':' command line, delegating to commands.complete."""

    def __init__(self, names) -> None:
        super().__init__(use_cache=False, case_sensitive=True)
        self._names = names

    async def get_suggestion(self, value: str) -> str | None:
        found = complete(value, list(self._names()))
        return found if found and found.startswith(value) and found != value else None


class AnimatedBranding(Static):
    """One short startup flourish, then a stable identity for the rest of the session."""

    def on_mount(self) -> None:
        app = self.app
        if getattr(app, "_branding_played", False):
            self.update(render_logo(app.alert))
            return
        app._branding_played = True
        if os.environ.get("ACAPILOT_STATIC"):
            self.update(render_logo(app.alert))
            return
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
        self._ticking = False

    def on_mount(self) -> None:
        self.set_interval(1.0, self._tick)
        self._draw()

    def _tick(self) -> None:
        """The 1 s tick: redraw, and let the screen refresh anything that shows time (updated 12s ago, spinner)."""
        self._ticking = True
        try:
            self._draw()
        finally:
            self._ticking = False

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
        tick = getattr(self.screen, "footer_tick", None)
        if tick is not None and self._ticking:
            tick()


class K9sScreen(Screen):
    """Shared chrome: info block, key hints, logo, framed body, breadcrumbs."""

    HINTS: tuple[tuple[str, str], ...] = ()
    HELP_SECTION = ""   # title of this screen's section in HelpScreen.SECTIONS
    CRUMBS: list[str] = []
    BINDINGS = [Binding("question_mark", "help", "Help", show=False), Binding("z", "zoom", "Zoom", show=False)]
    closed = False   # True once the user left (Esc) or the screen was removed: late worker results are ignored

    def action_back(self) -> None:
        """Esc: cancel what is still loading and go back at once. A thread worker cannot be killed, so its result
        is ignored when it arrives (see call_ui)."""
        self.closed = True
        try:
            self.workers.cancel_node(self)
        except Exception:
            pass
        self.app.pop_screen()

    def on_unmount(self) -> None:
        self.closed = True

    def call_ui(self, callback, *args, **kwargs):
        """call_from_thread for worker threads that drops the call when this screen has been left."""
        if self.closed:
            return None
        try:
            return self.app.call_from_thread(self._if_open, callback, *args, **kwargs)
        except Exception:
            if self.closed:
                return None
            raise

    def _if_open(self, callback, *args, **kwargs):
        if not self.closed:
            return callback(*args, **kwargs)
        return None

    def action_zoom(self) -> None:
        """Focus mode: hide the header block and the preview so the body gets more rows."""
        self.set_class(not self.has_class("-zoom"), "-zoom")
        self.refresh_zoom()

    def action_unzoom(self) -> None:
        self.remove_class("-zoom")
        self.refresh_zoom()

    def refresh_zoom(self) -> None:
        update = getattr(self, "_update_preview", None)   # the apps list shows or hides its preview itself
        if update:
            update()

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

    def action_help(self) -> None:
        from .modals import HelpScreen
        self.app.push_screen(HelpScreen(section=self.HELP_SECTION))

    # -- vim motions: j k ctrl+d ctrl+u G Home on the table, log or scroll view that is on screen --
    MOTION_KEYS = ("j", "k", "ctrl+d", "ctrl+u", "G", "home")

    def _motion_target(self):
        focused = self.focused
        if isinstance(focused, (Input, TextArea)):
            return None
        scrollable = (DataTable, Log, RichLog, ScrollableContainer)
        if isinstance(focused, scrollable) and self._shown(focused):
            return focused
        for kind in scrollable:
            for widget in self.query(kind):
                if self._shown(widget) and (kind is not ScrollableContainer or widget.max_scroll_y > 0):
                    return widget
        return None

    @staticmethod
    def _shown(widget) -> bool:
        return all(node.display for node in widget.ancestors_with_self if hasattr(node, "display")) \
            and widget.size.height > 0

    def on_key(self, event) -> None:
        if event.key not in self.MOTION_KEYS:
            return
        target = self._motion_target()
        if target is None:
            return
        event.stop()
        event.prevent_default()
        self.move_view(target, event.key)

    @staticmethod
    def move_view(target, key: str) -> None:
        page = max(1, target.size.height // 2)
        if isinstance(target, DataTable):
            last = target.row_count - 1
            if last < 0:
                return
            row = target.cursor_row
            new = {"j": row + 1, "k": row - 1, "ctrl+d": row + page, "ctrl+u": row - page,
                   "G": last, "home": 0}[key]
            target.move_cursor(row=max(0, min(last, new)), animate=False)
            return
        if key == "G":
            target.scroll_end(animate=False)
        elif key == "home":
            target.scroll_home(animate=False)
        else:
            step = {"j": 1, "k": -1, "ctrl+d": page, "ctrl+u": -page}[key]
            target.scroll_relative(y=step, animate=False)

    def on_screen_resume(self) -> None:
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
