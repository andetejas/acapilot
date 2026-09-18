"""k9s-style chrome: info block, key hints, logo, framed body, breadcrumbs."""
from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.screen import Screen
from textual.widgets import Static

from ..branding import C_ACTION, C_ALERT, C_BORDER, C_KEY, C_LABEL, C_SCOPE, C_VALUE, LOGO
from ..util import clip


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


def render_logo(alert: bool) -> Text:
    return Text(LOGO, style=f"bold {C_ALERT if alert else C_LABEL}")


class Crumbs(Static):
    """k9s-style breadcrumb bar: <apps> <ms-billing-service> <logs>."""

    def set_crumbs(self, crumbs: list[str]) -> None:
        t = Text()
        for i, crumb in enumerate(crumbs):
            last = i == len(crumbs) - 1
            t.append(f" <{crumb}> ", style=f"bold black on {C_LABEL if last else C_BORDER}")
            t.append(" ")
        self.update(t)


class K9sScreen(Screen):
    """Shared chrome: info block, key hints, logo, framed body, breadcrumbs."""

    HINTS: tuple[tuple[str, str], ...] = ()
    CRUMBS: list[str] = []

    def chrome(self) -> ComposeResult:
        with Horizontal(id="chrome"):
            yield Static(id="hdr-info")
            yield Static(id="hdr-keys")
            yield Static(render_logo(False), id="hdr-logo")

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
