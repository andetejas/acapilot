"""Live log view: colouring, selection, copy, save."""
from __future__ import annotations

import os
import re
import threading
from collections import deque
from datetime import datetime

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.widgets import Log, RichLog, Static

from ..branding import C_ALERT, C_LABEL, C_OK, C_SCOPE
from ..logs import LEVEL_STYLE, LevelHighlighter, LogStyler
from ..models import AppInfo
from .chrome import Crumbs, K9sScreen


class LogScreen(K9sScreen):
    AUTO_FOCUS = "#log"
    HINTS = (("drag+ctrl-c", "Copy selection"), ("y", "Copy all"), ("m", "Mark"),
             ("e", "Errors only"), ("w", "Wrap"), ("f", "Follow"), ("c", "Clear"), ("esc", "Back"))
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("e", "errors_only", "Errors only"),
        Binding("y", "copy_all", "Copy all"),
        Binding("m", "mark", "Mark"),
        Binding("s", "save", "Save to file"),
        Binding("w", "wrap", "Wrap"),
        Binding("f", "follow", "Follow"),
        Binding("c", "clear", "Clear"),
    ]

    def __init__(self, target: AppInfo, revision: str, replica: str, cname: str) -> None:
        super().__init__()
        self.target, self.revision, self.replica, self.cname = target, revision, replica, cname
        self._stop = threading.Event()
        self._close = None
        self.styler = LogStyler()
        self.highlighter = LevelHighlighter()
        self.history: deque[tuple[Text, str]] = deque(maxlen=10000)
        self.errors_only = False
        self.wrapped = False
        self.n_err = 0
        self.n_warn = 0
        self.source = "connecting…"

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        with Container(id="frame"):
            yield Log(id="log", highlight=True, max_lines=10000, auto_scroll=True)
            yield RichLog(id="wrapped", wrap=True, max_lines=10000, auto_scroll=True)
        yield Static(id="crumbs")
        yield Crumbs(id="crumbs-bar")

    def on_mount(self) -> None:
        self.query_one("#log", Log).highlighter = self.highlighter
        self.query_one("#wrapped", RichLog).display = False
        self.refresh_chrome()
        self.set_crumbs(["apps", self.target.env, self.target.name, "logs"])
        self.set_frame("logs", self.cname)
        self._update_crumbs()
        self.stream()

    @property
    def CRUMBS(self):
        return ["apps", self.target.env, self.target.name, "logs"]

    def info_rows(self):
        return [("Subscription", self.app.context_for(self.target), ""),
                ("Environment", self.target.env, f"bold {C_SCOPE}"),
                ("App", self.target.name, ""),
                ("Replica", self.replica, "dim"),
                ("Container", self.cname, ""),
                ("Source", self.source, "dim"),
                ("Errors", str(self.n_err), f"bold {C_ALERT if self.n_err else C_OK}"),
                ("Warnings", str(self.n_warn), f"bold {C_LABEL if self.n_warn else C_OK}")]

    # ---- rendering
    def _update_crumbs(self) -> None:
        t = Text()
        if self.errors_only:
            t.append(" errors only ", style=f"bold black on {C_ALERT}")
            t.append("  (e: show all)   ", style="dim")
        if self.wrapped:
            t.append("wrapped view: text selection is off here, press w to select & copy", style="yellow")
        else:
            t.append("drag with the mouse to select · ctrl+c copy selection · y copy all · s save to file",
                     style="dim")
        try:
            self.query_one("#crumbs", Static).update(t)
            self.refresh_chrome()
            self.set_frame("logs", self.cname, len(self.history))
        except Exception:
            pass

    def _visible(self, level: str) -> bool:
        return not self.errors_only or level in ("error", "meta", "marker")

    def _show_line(self, text: Text, level: str) -> None:
        plain = text.plain
        style = LEVEL_STYLE.get(level, "")
        if level == "meta" and text.style:
            style = str(text.style)
        for part in plain.split("\n"):
            self.highlighter.remember(part, style)
        self.query_one("#log", Log).write_line(plain)
        self.query_one("#wrapped", RichLog).write(text)

    def _write(self, text: Text, level: str) -> None:
        self.history.append((text, level))
        if level == "error":
            self.n_err += 1
        elif level == "warn":
            self.n_warn += 1
        try:
            if self._visible(level):
                self._show_line(text, level)
            if level in ("error", "warn") or len(self.history) % 25 == 0:
                self._update_crumbs()
        except Exception:
            pass  # screen already closed

    def _rerender(self) -> None:
        self.query_one("#log", Log).clear()
        self.query_one("#wrapped", RichLog).clear()
        for text, level in self.history:
            if self._visible(level):
                self._show_line(text, level)

    def _emit(self, text: Text, level: str = "meta") -> None:
        if self._stop.is_set():
            return
        try:
            self.app.call_from_thread(self._write, text, level)
        except RuntimeError:
            self._stop.set()

    def _status(self, msg: str) -> None:
        self._emit(Text(msg, style="red" if "failed" in msg else "yellow"))

    # ---- streaming
    @work(thread=True, exit_on_error=False)
    def stream(self) -> None:
        self._emit(Text("connecting to log stream…", style="dim"))
        try:
            lines, close, source = self.app.az.log_stream(
                self.target, self.revision, self.replica, self.cname, on_status=self._status)
        except Exception as exc:
            self._emit(Text(f"Could not open log stream: {exc}", style="bold red"))
            self._emit(Text("Check the same replica with:  az containerapp logs show -n "
                            f"{self.target.name} -g {self.target.rg} --revision {self.revision} "
                            f"--replica {self.replica} --container {self.cname} --tail 20", style="dim"))
            return
        self._close = close
        if self._stop.is_set():
            close()
            return
        self.source = source
        self._emit(Text(f"connected via {source} (esc to go back)", style="dim"))
        for line in lines:
            if self._stop.is_set():
                break
            self._emit(*self.styler.style(line))
        self._emit(Text("stream ended, the replica may have restarted or scaled in", style="yellow"))

    def on_unmount(self) -> None:
        self._stop.set()
        if self._close:
            try:
                self._close()
            except Exception:
                pass

    # ---- actions
    def _visible_text(self) -> str:
        return "\n".join(t.plain for t, lvl in self.history if lvl not in ("meta", "marker") and self._visible(lvl))

    def action_copy_all(self) -> None:
        text = self._visible_text()
        if not text:
            self.app.notify("Nothing to copy yet", severity="warning")
            return
        self.app.copy_text(text, f"{text.count(chr(10)) + 1} log lines")

    def action_save(self) -> None:
        text = self._visible_text()
        if not text:
            self.app.notify("Nothing to save yet", severity="warning")
            return
        folder = os.path.join(os.getcwd(), "acapilot-logs")
        os.makedirs(folder, exist_ok=True)
        suffix = "-errors" if self.errors_only else ""
        name = f"{self.target.name}-{self.replica}-{datetime.now():%Y%m%d-%H%M%S}{suffix}.log"
        path = os.path.join(folder, re.sub(r"[^\w.\-]", "_", name))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        self.app.notify(f"Saved to {path}", timeout=10)

    def action_errors_only(self) -> None:
        self.errors_only = not self.errors_only
        self._rerender()
        self._update_crumbs()

    def action_wrap(self) -> None:
        self.wrapped = not self.wrapped
        log, wrapped = self.query_one("#log", Log), self.query_one("#wrapped", RichLog)
        log.display, wrapped.display = not self.wrapped, self.wrapped
        (wrapped if self.wrapped else log).focus()
        self._update_crumbs()

    def action_follow(self) -> None:
        log, wrapped = self.query_one("#log", Log), self.query_one("#wrapped", RichLog)
        log.auto_scroll = wrapped.auto_scroll = not log.auto_scroll
        if log.auto_scroll:
            log.scroll_end(animate=False)
            wrapped.scroll_end(animate=False)
        self.app.notify("Following new lines" if log.auto_scroll else "Paused scrolling (f to resume)")

    def action_clear(self) -> None:
        self.history.clear()
        self.highlighter.styles.clear()
        self.n_err = self.n_warn = 0
        self._rerender()
        self._update_crumbs()

    def action_mark(self) -> None:
        """Insert a visual separator while following a busy stream."""
        marker = Text(f"{'─' * 24} MARK {datetime.now():%H:%M:%S} {'─' * 24}", style="dim")
        self._write(marker, "marker")
