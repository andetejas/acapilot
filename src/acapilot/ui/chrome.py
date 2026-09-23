"""k9s-style chrome: info block, key hints, logo, framed body, breadcrumbs."""
from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Static

from ..branding import (
    C_ACTION,
    C_ALERT,
    C_BORDER,
    C_KEY,
    C_LABEL,
    C_OK,
    C_SCOPE,
    C_VALUE,
    LOGO,
    logo_box,
)
from ..util import clip, now_ist


class Pet(Static):
    """Small status companion that walks inside the right-hand logo column."""

    DEFAULT_CSS = """
    Pet {
        width: 100%;
        height: 3;
        background: #000000;
        content-align: left middle;
    }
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


def render_info(rows: list[tuple[str, str, str]]) -> Text:
    t = Text()
    for label, value, style in rows:
        t.append(f"{label + ':':<17}", style=C_LABEL)
        t.append(f"{clip(value)}\n", style=style or f"bold {C_VALUE}")
    return t


def render_hints(hints: tuple[tuple[str, str], ...]) -> Text:
    """Two columns of <key> action, like k9s."""
    t = Text()
    half = (len(hints) + 1) // 2
    for i in range(half):
        pairs = [hints[i]] + ([hints[i + half]] if i + half < len(hints) else [])
        for key, action in pairs:
            t.append(f"<{key}>".rjust(13), style=f"bold {C_KEY}")
            t.append(f"  {action:<15}", style=C_ACTION)
        t.append("\n")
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
            title = "☁  A C A P I L O T  ☁" if self._frame > 1 else "A C A P I L O T"
            self.update(Text(logo_box([title, "────────►  ◄────────", "by Ande"]),
                             style=f"bold {C_LABEL}"))
        else:
            self.update(render_logo(self.app.alert))

    def _finish(self) -> None:
        self._animation.stop()   # the flourish plays once; before, this timer redrew the logo 5x a second forever
        self.update(render_logo(self.app.alert))


def render_logo(alert: bool) -> Text:
    return Text(LOGO, style=f"bold {C_ALERT if alert else C_LABEL}")


class Crumbs(Static):
    """k9s-style breadcrumb bar (<apps> <ms-billing-service> <logs>) with an IST clock at the right edge."""

    _crumbs: list[str] = []

    def on_mount(self) -> None:
        self.set_interval(1.0, self._draw)
        self._draw()

    def on_resize(self) -> None:
        self._draw()

    def set_crumbs(self, crumbs: list[str]) -> None:
        self._crumbs = list(crumbs)
        self._draw()

    def _draw(self) -> None:
        if self.screen is not self.app.screen:
            return
        t = Text()
        for i, crumb in enumerate(self._crumbs):
            last = i == len(self._crumbs) - 1
            t.append(f" <{crumb}> ", style=f"bold black on {C_LABEL if last else C_BORDER}")
            t.append(" ")
        clock = f"{now_ist():%d %b %Y  %H:%M:%S} IST"
        gap = self.size.width - t.cell_len - len(clock) - 1
        t.append(" " * max(gap, 1))
        t.append(clock, style=f"bold {C_LABEL}")
        self.update(t)


class K9sScreen(Screen):
    """Shared chrome: info block, key hints, logo, framed body, breadcrumbs."""

    HINTS: tuple[tuple[str, str], ...] = ()
    CRUMBS: list[str] = []

    def chrome(self) -> ComposeResult:
        with Horizontal(id="chrome"):
            yield Static(id="hdr-info")
            yield Static(id="hdr-keys")
            with Vertical(id="hdr-side"):
                yield AnimatedBranding(render_logo(False), id="hdr-logo")
                yield Pet()

    def info_rows(self) -> list[tuple[str, str, str]]:
        return []

    def refresh_chrome(self) -> None:
        try:
            self.query_one("#hdr-info", Static).update(render_info(self.info_rows()))
            self.query_one("#hdr-keys", Static).update(render_hints(self.HINTS))
            self.query_one("#hdr-logo", Static).update(render_logo(self.app.alert))
        except Exception:
            pass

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
            self.query_one(Crumbs).set_crumbs(crumbs)
        except Exception:
            pass

    def on_screen_resume(self) -> None:
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
