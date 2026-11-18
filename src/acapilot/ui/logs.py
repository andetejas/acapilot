"""Live log view: colouring, selection, copy, save."""
from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from datetime import datetime

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.widgets import Log, RichLog, Static

from ..branding import C_ALERT, C_LABEL, C_OK, C_SCOPE
from ..logs import LEVEL_STYLE, LevelHighlighter, LogStyler, badge, style_event
from ..models import AppInfo
from .chrome import K9sScreen


class LogScreen(K9sScreen):
    AUTO_FOCUS = "#log"
    HINTS = (("f", "Follow"), ("e", "Errors only"), ("a", "App/System"), ("y", "Copy all"), ("w", "Wrap"),
             ("esc", "Back"))
    HELP_SECTION = "Logs"
    SOURCES = ("all", "app", "system")
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("e", "errors_only", "Errors only"),
        Binding("a", "sources", "App/System"),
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
        self._closers: list = []
        self.styler = LogStyler()
        self.highlighter = LevelHighlighter()
        # (line with badge, level, source): source is "app" (container output) or "system" (Azure events)
        self.history: deque[tuple[Text, str, str]] = deque(maxlen=10000)
        # Lines from the stream threads wait here and are drawn in batches (see _drain): one UI round trip per
        # line made busy logs lag and stutter.
        self._pending: deque[tuple[Text, str, str]] = deque(maxlen=20000)
        self.sources = "all"
        self._crumbs_at = 0.0
        self.errors_only = False
        self.wrapped = False
        self.n_err = 0
        self.n_warn = 0
        self.source = "connecting…"
        self.system_source = "connecting…"

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        with Container(id="frame"):
            yield Log(id="log", highlight=True, max_lines=10000, auto_scroll=True)
            yield RichLog(id="wrapped", wrap=True, max_lines=10000, auto_scroll=True)
        yield Static(id="crumbs")
        yield from self.footer()

    def on_mount(self) -> None:
        self.query_one("#log", Log).highlighter = self.highlighter
        self.query_one("#wrapped", RichLog).display = False
        self.refresh_chrome()
        self.set_crumbs(["apps", self.target.env, self.target.name, "logs"])
        self.set_frame("logs", self.cname)
        self._update_crumbs()
        self.set_interval(0.1, self._drain)
        if getattr(self.app, "view_wrap", False):
            self.action_wrap()   # the remembered wrap setting
        self.stream()
        if hasattr(self.app.az, "system_stream"):
            self.stream_system()

    @property
    def CRUMBS(self):
        return ["apps", self.target.env, self.target.name, "logs"]

    def info_rows(self):
        return [("Subscription", self.app.context_for(self.target), ""),
                ("Environment", self.target.env, f"bold {C_SCOPE}"),
                ("App", self.target.name, ""),
                ("Replica", self.replica, "dim"),
                ("Container", self.cname, ""),
                ("Sources", f"app: {self.source} · system: {self.system_source}", "dim"),
                ("Errors", str(self.n_err), f"bold {C_ALERT if self.n_err else C_OK}"),
                ("Warnings", str(self.n_warn), f"bold {C_LABEL if self.n_warn else C_OK}")]

    # ---- rendering
    def _update_crumbs(self) -> None:
        t = Text()
        if self.sources != "all":
            t.append(f" {self.sources} only ", style=f"bold black on {C_SCOPE}")
            t.append("  (a: both)   ", style="dim")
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

    def _visible(self, level: str, source: str = "app") -> bool:
        if level == "marker":
            return True
        if self.sources != "all" and source != self.sources:
            return False
        return not self.errors_only or level in ("error", "meta")

    def _show_lines(self, lines: list[tuple[Text, str]]) -> None:
        """Draw lines into the view that is showing; the hidden one is rebuilt when you switch (w)."""
        if not lines:
            return
        if self.wrapped:
            wrapped = self.query_one("#wrapped", RichLog)
            for text, _level in lines:
                wrapped.write(text)
            return
        plains = []
        for text, level in lines:
            plain = text.plain
            style = LEVEL_STYLE.get(level, "")
            if level == "meta" and text.spans:
                style = str(text.spans[-1].style)  # the status message's own colour, after the badge
            for part in plain.split("\n"):
                self.highlighter.remember(part, style)
            plains.append(plain)
        self.query_one("#log", Log).write_lines(plains)

    def _write(self, text: Text, level: str, source: str = "app") -> None:
        """Queue a line; safe from any thread. It appears on screen within 0.1 s."""
        self._pending.append((text, level, source))

    def _drain(self, limit: int = 3000) -> None:
        batch = []
        while self._pending and len(batch) < limit:
            batch.append(self._pending.popleft())
        if not batch:
            return
        shown, noteworthy = [], False
        for text, level, source in batch:
            self.history.append((text, level, source))
            if level == "error":
                self.n_err += 1
            elif level == "warn":
                self.n_warn += 1
            noteworthy = noteworthy or level in ("error", "warn")
            if self._visible(level, source):
                shown.append((text, level))
        try:
            self._show_lines(shown)
            now = time.monotonic()
            if noteworthy or now - self._crumbs_at >= 1.0:   # header counters: at most once a second
                self._crumbs_at = now
                self._update_crumbs()
        except Exception:
            pass  # screen already closed

    def _rerender(self) -> None:
        self.query_one("#log", Log).clear()
        self.query_one("#wrapped", RichLog).clear()
        self._show_lines([(text, level) for text, level, source in self.history if self._visible(level, source)])

    def _emit(self, text: Text, level: str = "meta", source: str = "app", kind: str = "STS") -> None:
        """Queue one line for the UI thread, prefixed with its source and stream badges."""
        if self._stop.is_set():
            return
        line = badge(source, kind)
        line.append_text(text)
        self._pending.append((line, level, source))

    def _status(self, msg: str) -> None:
        self._emit(Text(msg, style="red" if "failed" in msg else "yellow"))

    def _system_status(self, msg: str) -> None:
        self._emit(Text(msg, style="red" if "failed" in msg else "yellow"), source="system")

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
        self._closers.append(close)
        if self._stop.is_set():
            close()
            return
        self.source = source
        self._emit(Text(f"connected via {source} (esc to go back)", style="dim"))
        for line in lines:
            if self._stop.is_set():
                break
            if self._is_tls_failure(line):
                self._emit(Text("TLS certificate verification failed. Run `acapilot doctor`; on Windows, run "
                                "`acapilot fix-certs` (one command; certificate checks stay on).",
                                style="bold red"))
                break
            text, level = self.styler.style(line)
            self._emit(text, level, "app", self.styler.stream)
        self._emit(Text("stream ended, the replica may have restarted or scaled in", style="yellow"))

    @work(thread=True, exit_on_error=False)
    def stream_system(self) -> None:
        """Azure's system events for the app (scaling, image pulls, probes, restarts), next to its output."""
        try:
            lines, close, source = self.app.az.system_stream(self.target, on_status=self._system_status)
        except Exception as exc:
            self.system_source = "unavailable"
            self._emit(Text(f"System events unavailable: {exc}", style="dim"), source="system")
            return
        self._closers.append(close)
        if self._stop.is_set():
            close()
            return
        self.system_source = source
        self._emit(Text(f"system events via {source}", style="dim"), source="system")
        for line in lines:
            if self._stop.is_set():
                break
            if self._is_tls_failure(line):
                self._emit(Text("TLS certificate verification failed. Run `acapilot doctor`; on Windows, run "
                                "`acapilot fix-certs` (one command; certificate checks stay on).",
                                style="bold red"), source="system")
                break
            text, level = style_event(line)
            self._emit(text, level, "system", "STS")

    @staticmethod
    def _is_tls_failure(line: str) -> bool:
        text = line.lower()
        return "certificate_verify_failed" in text or "certificate verify failed" in text

    def on_unmount(self) -> None:
        self._stop.set()
        for close in self._closers:
            try:
                close()
            except Exception:
                pass

    # ---- actions
    def _visible_text(self) -> str:
        return "\n".join(t.plain for t, lvl, src in self.history
                         if lvl not in ("meta", "marker") and self._visible(lvl, src))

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

    def action_sources(self) -> None:
        """a: show app output and system events together, only the app, or only system events."""
        self.sources = self.SOURCES[(self.SOURCES.index(self.sources) + 1) % len(self.SOURCES)]
        self._rerender()
        self._update_crumbs()
        self.app.notify({"all": "Showing app output and system events", "app": "Showing app output only",
                         "system": "Showing system events only"}[self.sources], timeout=3)

    def action_errors_only(self) -> None:
        self.errors_only = not self.errors_only
        self._rerender()
        self._update_crumbs()

    def action_wrap(self) -> None:
        self.wrapped = not self.wrapped
        self.app.remember_wrap(self.wrapped)
        log, wrapped = self.query_one("#log", Log), self.query_one("#wrapped", RichLog)
        log.display, wrapped.display = not self.wrapped, self.wrapped
        self._rerender()   # only the visible view is kept up to date while streaming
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
