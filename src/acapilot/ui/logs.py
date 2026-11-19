"""Live log view: colouring, selection, copy, save."""
from __future__ import annotations

import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import requests
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.widgets import Input, Log, RichLog, Static, TextArea

from ..azure import AzureError
from ..branding import C_ALERT, C_FOCUS, C_LABEL, C_OK, C_PANEL, C_SCOPE, C_WARN
from ..logreport import build_markdown
from ..logs import LEVEL_STYLE, LevelHighlighter, LogStyler, badge, humanize_json, split_badge, style_event
from ..models import AppInfo
from .chrome import K9sScreen
from .logsearch import Query, matching_lines, nearest_index, parse_clock, parse_query, step

IST = timezone(timedelta(hours=5, minutes=30))
_STAMP = re.compile(r"^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?\s*")
CHIPS = (("all", "1", "ALL"), ("error", "2", "ERR"), ("warn", "3", "WARN"), ("info", "4", "INFO"))
LEVEL_WORDS = {"error": "errors only", "warn": "warnings only", "info": "info + debug only"}
MATCH_STYLE = f"bold black on {C_WARN}"


def line_time(plain: str) -> datetime | None:
    """The time of a log line (IST), read from its timestamp; the streams are UTC. None when it has none."""
    offset = split_badge(plain)[2]
    m = _STAMP.match(plain[offset:])
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=timezone.utc).astimezone(IST)
    except ValueError:
        return None


class SearchHighlighter(LevelHighlighter):
    """Level colours plus the current search matches."""

    def __init__(self) -> None:
        super().__init__()
        self.query: Query | None = None

    def highlight(self, text: Text) -> None:
        super().highlight(text)
        if self.query:
            for start, end in self.query.spans(text.plain):
                text.stylize(MATCH_STYLE, start, end)


class BoxInput(Input):
    """The search / time box: esc closes it instead of leaving the screen."""
    BINDINGS = [Binding("escape", "close_box", "Close", show=False)]

    def action_close_box(self) -> None:
        self.screen.close_box()


class Chips(Static):
    """ALL / ERR / WARN / INFO with live counts; click one (or press 1-4) to filter."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.ranges: list[tuple[int, int, str]] = []

    def on_click(self, event) -> None:
        for start, end, level in self.ranges:
            if start <= event.x < end:
                event.stop()
                self.screen.set_level(level)
                return


class LogScreen(K9sScreen):
    AUTO_FOCUS = "#log"
    HINTS = (("/", "Search"), ("f", "Follow"), ("e", "Errors only"), ("y", "Copy all"), ("Y", "Copy md"),
             ("esc", "Back"))
    HELP_SECTION = "Logs"
    DEFAULT_CSS = (
        "LogScreen #chips { height: 1; padding: 0 1; }\n"
        "LogScreen #box { height: 1; border: none; padding: 0 1; display: none; background: " + C_PANEL + "; }\n"
        "LogScreen #box:focus { background: " + C_FOCUS + "; }\n")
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
        Binding("slash", "search", "Search"),
        Binding("n", "next_match", "Next match", show=False),
        Binding("N", "prev_match", "Previous match", show=False),
        Binding("1", "set_level('all')", "All", show=False),
        Binding("2", "set_level('error')", "Errors", show=False),
        Binding("3", "set_level('warn')", "Warnings", show=False),
        Binding("4", "set_level('info')", "Info", show=False),
        Binding("J", "humanize", "Readable JSON", show=False),
        Binding("t", "jump_time", "Jump to time", show=False),
        Binding("Y", "copy_markdown", "Copy markdown", show=False),
    ]

    def __init__(self, target: AppInfo, revision: str, replica: str, cname: str) -> None:
        super().__init__()
        self.target, self.revision, self.replica, self.cname = target, revision, replica, cname
        self._stop = threading.Event()
        self._closers: list = []
        self.styler = LogStyler()
        self.highlighter = SearchHighlighter()
        # (line with badge, level, source): source is "app" (container output) or "system" (Azure events)
        self.history: deque[tuple[Text, str, str]] = deque(maxlen=10000)
        # Lines from the stream threads wait here and are drawn in batches (see _drain): one UI round trip per
        # line made busy logs lag and stutter.
        self._pending: deque[tuple[Text, str, str]] = deque(maxlen=20000)
        # Parsed line times (IST), parallel to `history` (same length, same order).
        self._times: deque[datetime | None] = deque(maxlen=10000)
        self.sources = "all"
        self._crumbs_at = 0.0
        self.level_filter = "all"   # all / error / warn / info (the chips; `e` is the error chip)
        self.wrapped = False
        self.n_err = 0
        self.n_warn = 0
        self.n_info = 0
        self.n_debug = 0
        self.n_all = 0
        self.humanize = False
        self._query: Query | None = None     # search text or the `&` filter, whichever was typed last
        self._filter = False                 # True: `&text`, only matching lines are shown
        self._box_raw = ""
        self._box_mode = "search"
        self._cur: int | None = None         # log line of the current match
        self._rev = 0                        # bumped whenever the shown lines change (match cache key)
        self._match_cache: tuple = (None, [])
        self._held = False                   # paused on purpose (f, or a jump); scrolling away is detected separately
        self._missed = 0                     # lines that arrived while paused
        self._was_paused = False
        self.source = "connecting…"
        self.system_source = "connecting…"

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        yield Chips(id="chips")
        with Container(id="frame"):
            yield Log(id="log", highlight=True, max_lines=10000, auto_scroll=True)
            yield RichLog(id="wrapped", wrap=True, max_lines=10000, auto_scroll=True)
        yield BoxInput(id="box")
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

    @property
    def errors_only(self) -> bool:
        return self.level_filter == "error"

    @errors_only.setter
    def errors_only(self, value: bool) -> None:
        self.level_filter = "error" if value else "all"

    # ---- rendering
    def _chips_text(self) -> tuple[Text, list[tuple[int, int, str]]]:
        counts = {"all": self.n_all, "error": self.n_err, "warn": self.n_warn, "info": self.n_info + self.n_debug}
        text, ranges = Text(), []
        for level, key, label in CHIPS:
            if text.cell_len:
                text.append(" ")
            chip = f"[{key} {label} {counts[level]}]"
            style = f"bold black on {C_LABEL}" if self.level_filter == level else (
                f"bold {C_ALERT}" if level == "error" and counts[level] else
                f"bold {C_WARN}" if level == "warn" and counts[level] else "")
            ranges.append((text.cell_len, text.cell_len + len(chip), level))
            text.append(chip, style=style)
        if self.n_debug:
            text.append(f"  (debug {self.n_debug})", style="dim")
        return text, ranges

    def _status_text(self) -> Text:
        t = Text()
        if self.sources != "all":
            t.append(f" {self.sources} only ", style=f"bold black on {C_SCOPE}")
            t.append("  (a: both)   ", style="dim")
        if self.level_filter != "all":
            t.append(f" {LEVEL_WORDS[self.level_filter]} ", style=f"bold black on {C_ALERT}")
            t.append("  (1: show all)   " if self.level_filter != "error" else "  (e: show all)   ", style="dim")
        if self._query:
            if self._filter:
                t.append(f" filter: {self._query.text} ", style=f"bold black on {C_LABEL}")
                t.append("  (/ then enter on an empty box: clear)   ", style="dim")
            else:
                matches = self._matches()
                if not matches:
                    t.append(f" no match for {self._query.text} ", style=f"bold black on {C_ALERT}")
                else:
                    at = matches.index(self._cur) + 1 if self._cur in matches else "-"
                    t.append(f" match {at}/{len(matches)} ", style=f"bold black on {C_OK}")
                t.append("  (n / N: next / previous)   ", style="dim")
        if self._was_paused:
            t.append(self._paused_label(), style=f"bold black on {C_WARN}")
            t.append("   ")
        if self.wrapped:
            t.append("wrapped view: text selection is off here, press w to select & copy", style="yellow")
        else:
            t.append("drag with the mouse to select · ctrl+c copy selection · y copy all · s save to file",
                     style="dim")
        return t

    def _paused_label(self) -> str:
        return f" || paused - {self._missed} new - End to follow " if self._missed else " || paused - End to follow "

    def _update_status(self) -> None:
        """The chips and the status line (cheap enough to run for every batch of lines)."""
        try:
            chips = self.query_one("#chips", Chips)
            text, chips.ranges = self._chips_text()
            chips.update(text)
            self.query_one("#crumbs", Static).update(self._status_text())
        except Exception:
            pass

    def _update_crumbs(self) -> None:
        self._update_status()
        try:
            self.refresh_chrome()
            self.set_frame("logs", self.cname, len(self.history))
        except Exception:
            pass

    def _visible(self, level: str, source: str = "app", plain: str | None = None) -> bool:
        if level == "marker":
            return True
        if self.sources != "all" and source != self.sources:
            return False
        if self.level_filter != "all" and level != "meta":
            wanted = {"error": ("error",), "warn": ("warn",), "info": ("info", "debug")}[self.level_filter]
            if level not in wanted:
                return False
        if self._filter and self._query and plain is not None:
            return bool(self._query.spans(self._shown_plain(plain)))
        return True

    def _shown_plain(self, plain: str) -> str:
        """What the log shows for a line: itself, or its readable form when it is a JSON line and J is on."""
        if not self.humanize:
            return plain
        offset = split_badge(plain)[2]
        m = _STAMP.match(plain[offset:])
        head = offset + (m.end() if m else 0)
        body = plain[head:]
        return plain[:head] + humanize_json(body) if body.lstrip().startswith("{") else plain

    def _show_lines(self, lines: list[tuple[Text, str]]) -> None:
        """Draw lines into the view that is showing; the hidden one is rebuilt when you switch (w)."""
        if not lines:
            return
        self._rev += 1
        if self.wrapped:
            wrapped = self.query_one("#wrapped", RichLog)
            for text, level in lines:
                shown = self._shown_plain(text.plain)
                wrapped.write(text if shown == text.plain else Text(shown, style=LEVEL_STYLE.get(level, "")))
            return
        plains = []
        for text, level in lines:
            plain = self._shown_plain(text.plain)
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

    # ---- follow / pause
    def _view(self):
        return self.query_one("#wrapped" if self.wrapped else "#log")

    def _paused_now(self) -> bool:
        """Paused on purpose, or the user scrolled away from the bottom (Log only follows while at the end)."""
        if self._held:
            return True
        try:
            view = self._view()
        except Exception:
            return False
        return view.max_scroll_y - view.scroll_y >= 1.5

    def _hold(self) -> None:
        self._held = True
        for view in (self.query_one("#log", Log), self.query_one("#wrapped", RichLog)):
            view.auto_scroll = False

    def _resume(self) -> None:
        self._held = False
        self._missed = 0
        self._was_paused = False
        for view in (self.query_one("#log", Log), self.query_one("#wrapped", RichLog)):
            view.auto_scroll = True
            view.scroll_end(animate=False)
        self._update_status()

    def _count(self, level: str) -> None:
        if level in ("meta", "marker"):
            return
        self.n_all += 1
        if level == "error":
            self.n_err += 1
        elif level == "warn":
            self.n_warn += 1
        elif level == "debug":
            self.n_debug += 1
        else:
            self.n_info += 1

    def _drain(self, limit: int = 3000) -> None:
        try:
            paused = self._paused_now()
        except Exception:
            paused = False
        batch = []
        while self._pending and len(batch) < limit:
            batch.append(self._pending.popleft())
        if not batch:
            if paused != self._was_paused:
                self._was_paused = paused
                self._update_status()
            return
        shown, noteworthy = [], False
        for text, level, source in batch:
            self.history.append((text, level, source))
            self._times.append(line_time(text.plain))
            self._count(level)
            noteworthy = noteworthy or level in ("error", "warn")
            if self._visible(level, source, text.plain):
                shown.append((text, level))
        if paused:
            self._missed += len(shown)
        self._was_paused = paused
        try:
            self._show_lines(shown)
            now = time.monotonic()
            if noteworthy or now - self._crumbs_at >= 1.0:   # header counters: at most once a second
                self._crumbs_at = now
                self._update_crumbs()
            else:
                self._update_status()
        except Exception:
            pass  # screen already closed

    def _rerender(self) -> None:
        self._resume()
        self._cur = None
        self.query_one("#log", Log).clear()
        self.query_one("#wrapped", RichLog).clear()
        self._show_lines([(text, level) for text, level, source in self.history
                          if self._visible(level, source, text.plain)])
        self._rev += 1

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
    # A stream that breaks mid-way (network drop, Log Analytics gave up) is opened again after these pauses.
    RECONNECT_DELAYS = (2, 5, 10, 30)
    RECONNECT_TRIES = 5
    TLS_HELP = ("TLS certificate verification failed. Run `acapilot doctor`; on Windows, run "
                "`acapilot fix-certs` (one command; certificate checks stay on).")

    def _stopped(self) -> bool:
        """The screen was closed, or its stream worker was cancelled."""
        if self._stop.is_set():
            return True
        try:
            from textual.worker import get_current_worker
            return get_current_worker().is_cancelled
        except Exception:
            return False

    def _adopt(self, close) -> bool:
        """Remember a stream's close function; False (and closed at once) when the screen is already gone."""
        self._closers.append(close)
        if self._stopped():
            close()
            return False
        return True

    def _pump(self, lines, source: str) -> tuple[str, str, int]:
        """Show the lines of one opened stream until it ends.

        Returns (how, reason, lines read): how is "ended" (the source finished), "stopped" (screen closed),
        "tls" (certificate failure, not worth reconnecting) or "broken" (failed mid-way, worth reconnecting).
        """
        count = 0
        try:
            for line in lines:
                if self._stopped():
                    return "stopped", "", count
                count += 1
                if self._is_tls_failure(line):
                    self._emit(Text(self.TLS_HELP, style="bold red"), source=source)
                    return "tls", "TLS certificate verification failed", count
                if source == "system":
                    text, level = style_event(line)
                    self._emit(text, level, "system", "STS")
                else:
                    text, level = self.styler.style(line)
                    self._emit(text, level, "app", self.styler.stream)
        except (AzureError, requests.RequestException) as exc:
            if self._stopped():
                return "stopped", "", count
            return "broken", str(exc) or type(exc).__name__, count
        return ("stopped" if self._stopped() else "ended"), "", count

    def _follow(self, open_stream, lines, source: str) -> str:
        """Pump `lines`; when it breaks, reconnect with backoff. Returns the reason it finally broke ("" if it
        ended normally or the screen was closed)."""
        how, reason, _ = self._pump(lines, source)
        tries = 0
        while how == "broken" and not self._stopped():
            if tries >= self.RECONNECT_TRIES:
                return reason
            delay = self.RECONNECT_DELAYS[min(tries, len(self.RECONNECT_DELAYS) - 1)]
            tries += 1
            self._emit(Text(f"stream interrupted: {reason} - reconnecting in {delay}s", style="yellow"),
                       source=source)
            if self._stop.wait(delay) or self._stopped():
                return ""
            try:
                lines, close, label = open_stream()
            except Exception as exc:
                reason = str(exc) or type(exc).__name__
                continue
            if not self._adopt(close):
                return ""
            if source == "system":
                self.system_source = label
            else:
                self.source = label
            self._emit(Text(f"reconnected via {label}", style="dim"), source=source)
            how, reason, count = self._pump(lines, source)
            if count:
                tries = 0   # it worked for a while: a later break gets the full set of retries again
        return reason if how == "broken" else ""

    def _open_app_stream(self):
        return self.app.az.log_stream(self.target, self.revision, self.replica, self.cname, on_status=self._status)

    def _open_system_stream(self):
        return self.app.az.system_stream(self.target, on_status=self._system_status)

    @work(thread=True, exit_on_error=False)
    def stream(self) -> None:
        self._emit(Text("connecting to log stream…", style="dim"))
        try:
            lines, close, source = self._open_app_stream()
        except Exception as exc:
            self._emit(Text(f"Could not open log stream: {exc}", style="bold red"))
            self._emit(Text("Check the same replica with:  az containerapp logs show -n "
                            f"{self.target.name} -g {self.target.rg} --revision {self.revision} "
                            f"--replica {self.replica} --container {self.cname} --tail 20", style="dim"))
            return
        if not self._adopt(close):
            return
        self.source = source
        self._emit(Text(f"connected via {source} (esc to go back)", style="dim"))
        reason = self._follow(self._open_app_stream, lines, "app")
        if self._stopped():
            return
        if reason:
            self._emit(Text(f"stream ended: {reason}", style="bold red"))
        else:
            self._emit(Text("stream ended, the replica may have restarted or scaled in", style="yellow"))

    @work(thread=True, exit_on_error=False)
    def stream_system(self) -> None:
        """Azure's system events for the app (scaling, image pulls, probes, restarts), next to its output."""
        try:
            lines, close, source = self._open_system_stream()
        except Exception as exc:
            self.system_source = "unavailable"
            self._emit(Text(f"System events unavailable: {exc}", style="dim"), source="system")
            return
        if not self._adopt(close):
            return
        self.system_source = source
        self._emit(Text(f"system events via {source}", style="dim"), source="system")
        reason = self._follow(self._open_system_stream, lines, "system")
        if reason and not self._stopped():
            self._emit(Text(f"stream ended: {reason}", style="bold red"), source="system")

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
    def _entries(self) -> list[tuple[Text, str, str]]:
        """History lines that are on screen and worth copying (no status messages or markers)."""
        return [(t, lvl, src) for t, lvl, src in self.history
                if lvl not in ("meta", "marker") and self._visible(lvl, src, t.plain)]

    def _visible_text(self) -> str:
        return "\n".join(t.plain for t, _lvl, _src in self._entries())

    def action_copy_all(self) -> None:
        text = self._visible_text()
        if not text:
            self.app.notify("Nothing to copy yet", severity="warning")
            return
        self.app.copy_text(text, f"{text.count(chr(10)) + 1} log lines")

    def _filter_labels(self) -> list[str]:
        labels = []
        if self.sources != "all":
            labels.append(f"source: {self.sources} only")
        if self.level_filter != "all":
            labels.append(f"level: {LEVEL_WORDS[self.level_filter]}")
        if self._filter and self._query:
            labels.append(f"text: {self._query.text}")
        return labels

    def action_copy_markdown(self) -> None:
        """Y: the visible lines as markdown for an incident chat, with secrets masked (plain y is not masked)."""
        entries = self._entries()
        if not entries:
            self.app.notify("Nothing to copy yet", severity="warning")
            return
        times = self._sync_times()
        seen = [when for (t, lvl, src), when in zip(self.history, times, strict=False)
                if when is not None and lvl not in ("meta", "marker") and self._visible(lvl, src, t.plain)]
        window = ""
        if seen:
            first, last = seen[0], seen[-1]
            window = (f"{first:%d %b %H:%M:%S} - {last:%H:%M:%S} IST" if first.date() == last.date()
                      else f"{first:%d %b %H:%M:%S} - {last:%d %b %H:%M:%S} IST")
        counts = {"total": len(entries)}
        for level in ("error", "warn", "info", "debug"):
            n = sum(1 for _t, lvl, _s in entries if lvl == level)
            if n or level != "debug":
                counts[level] = n
        text = build_markdown(
            app=self.target.name, env=self.target.env, revision=self.revision, replica=self.replica,
            source=f"app: {self.source}; system: {self.system_source}", window=window, counts=counts,
            filters=self._filter_labels(), lines=[t.plain for t, _l, _s in entries], mask=True)
        self.app.copy_text(text, f"{len(entries)} log lines as masked markdown")

    def _sync_times(self) -> list[datetime | None]:
        if len(self._times) != len(self.history):
            self._times = deque((line_time(t.plain) for t, _l, _s in self.history), maxlen=10000)
        return list(self._times)

    def action_save(self) -> None:
        text = self._visible_text()
        if not text:
            self.app.notify("Nothing to save yet", severity="warning")
            return
        folder = os.path.join(os.getcwd(), "acapilot-logs")
        os.makedirs(folder, exist_ok=True)
        suffix = {"all": "", "error": "-errors", "warn": "-warnings", "info": "-info"}[self.level_filter]
        name = f"{self.target.name}-{self.replica}-{datetime.now():%Y%m%d-%H%M%S}{suffix}.log"
        path = os.path.join(folder, re.sub(r"[^\w.\-]", "_", name))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        self.app.notify(f"Saved to {path}", timeout=10)

    # ---- search, filter, jump to a time
    def _open_box(self, mode: str) -> None:
        if self.wrapped:
            self.action_wrap()   # search and jumps work on the selectable view
        box = self.query_one("#box", BoxInput)
        self._box_mode = mode
        box.placeholder = ("search: text or re:regex   &text keeps only matching lines   (esc closes)"
                           if mode == "search" else "jump to time HH:MM (IST)   (esc closes)")
        box.value = self._box_raw if mode == "search" else ""
        box.cursor_position = len(box.value)
        box.display = True
        box.focus()

    def close_box(self) -> None:
        box = self.query_one("#box", BoxInput)
        box.display = False
        self._view().focus()

    def action_search(self) -> None:
        self._open_box("search")

    def action_jump_time(self) -> None:
        self._open_box("time")

    @on(Input.Submitted, "#box")
    def _box_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        raw = event.value
        done = self._apply_search(raw) if self._box_mode == "search" else self._jump_time(raw)
        if done:
            self.close_box()

    def _apply_search(self, raw: str) -> bool:
        raw = raw.strip()
        as_filter = raw.startswith("&")
        try:
            query = parse_query(raw[1:] if as_filter else raw)
        except ValueError as exc:
            self.app.notify(str(exc), severity="error")
            return False
        self._box_raw = raw if query.text else ""
        self._query = query if query.text else None
        self._filter = as_filter and bool(query.text)
        self.highlighter.query = self._query
        self._rerender()
        self._update_status()
        if self._query and not self._filter:
            matches = self._matches()
            if matches:
                self._goto_match(step(matches, len(self.query_one("#log", Log).lines), forward=False), matches)
            else:
                self.app.notify(f"No match for {self._query.text}", severity="warning", timeout=3)
        self._update_crumbs()
        return True

    def _matches(self) -> list[int]:
        """Log line numbers that match the search (cached until the shown lines change)."""
        if not self._query or self._filter:
            return []
        key = (self._rev, self._query)
        if self._match_cache[0] != key:
            try:
                lines = self.query_one("#log", Log).lines
            except Exception:
                return []
            self._match_cache = (key, matching_lines(self._query, lines))
        return self._match_cache[1]

    def _goto_line(self, line: int) -> None:
        log = self.query_one("#log", Log)
        self._hold()
        target = max(0, line - log.size.height // 2)
        log.scroll_to(y=target, animate=False)
        # Textual queues its own scroll-to-end when lines are written while following; on a slow machine it can run
        # after this jump. Pin the position again once the pending refresh work is done.
        log.call_after_refresh(self._pin_jump, log, target)
        self._was_paused = True

    def _pin_jump(self, log: Log, target: int, rounds: int = 3) -> None:
        # Textual's scroll_end itself defers once more, so pin a few times: the last one always wins.
        if self._held and self.is_attached and not self.wrapped:
            log.scroll_to(y=target, animate=False)
            if rounds > 1:
                log.call_after_refresh(self._pin_jump, log, target, rounds - 1)

    def _goto_match(self, pos: int | None, matches: list[int]) -> None:
        if pos is None:
            return
        self._cur = matches[pos]
        self._goto_line(self._cur)
        self._update_status()

    def _step_match(self, forward: bool) -> None:
        if not self._query or self._filter:
            self.app.notify("No search yet: press / and type text or re:regex", timeout=3)
            return
        matches = self._matches()
        if not matches:
            self.app.notify(f"No match for {self._query.text}", severity="warning", timeout=3)
            return
        lines = len(self.query_one("#log", Log).lines)
        cur = self._cur if self._cur is not None else (-1 if forward else lines)
        self._goto_match(step(matches, cur, forward), matches)

    def action_next_match(self) -> None:
        self._step_match(True)

    def action_prev_match(self) -> None:
        self._step_match(False)

    def _jump_time(self, raw: str) -> bool:
        clock = parse_clock(raw)
        if clock is None:
            self.app.notify("Type a time like 14:30 (IST)", severity="warning")
            return False
        times, starts, row = [], [], 0
        for (text, level, source), when in zip(self.history, self._sync_times(), strict=False):
            if not self._visible(level, source, text.plain):
                continue
            times.append(when)
            starts.append(row)
            row += len(self._shown_plain(text.plain).splitlines())
        index = nearest_index(times, clock)
        if index is None:
            self.app.notify("These lines have no timestamps to jump by", severity="warning")
            return False
        self._goto_line(starts[index])
        self._update_status()
        when = times[index]
        self.app.notify(f"Jumped to {when:%H:%M:%S} IST", timeout=3)
        return True

    def action_humanize(self) -> None:
        self.humanize = not self.humanize
        self._rerender()
        self._update_crumbs()
        self.app.notify("JSON lines shown as readable text (J: raw)" if self.humanize
                        else "JSON lines shown as written", timeout=3)

    def action_set_level(self, level: str) -> None:
        self.set_level(level)

    def set_level(self, level: str) -> None:
        self.level_filter = level if level in ("all", "error", "warn", "info") else "all"
        self._rerender()
        self._update_crumbs()

    def on_key(self, event) -> None:
        if event.key in ("G", "end") and not isinstance(self.focused, (Input, TextArea)):
            event.stop()
            event.prevent_default()
            self._resume()
            return
        super().on_key(event)

    def action_sources(self) -> None:
        """a: show app output and system events together, only the app, or only system events."""
        self.sources = self.SOURCES[(self.SOURCES.index(self.sources) + 1) % len(self.SOURCES)]
        self._rerender()
        self._update_crumbs()
        self.app.notify({"all": "Showing app output and system events", "app": "Showing app output only",
                         "system": "Showing system events only"}[self.sources], timeout=3)

    def action_errors_only(self) -> None:
        self.set_level("all" if self.errors_only else "error")

    def action_wrap(self) -> None:
        self.wrapped = not self.wrapped
        self.app.remember_wrap(self.wrapped)
        log, wrapped = self.query_one("#log", Log), self.query_one("#wrapped", RichLog)
        log.display, wrapped.display = not self.wrapped, self.wrapped
        self._rerender()   # only the visible view is kept up to date while streaming
        (wrapped if self.wrapped else log).focus()
        self._update_crumbs()

    def action_follow(self) -> None:
        if self._paused_now():
            self._resume()
            self.app.notify("Following new lines")
        else:
            self._hold()
            self._was_paused = True
            self._update_status()
            self.app.notify("Paused scrolling (f to resume)")

    def action_clear(self) -> None:
        self.history.clear()
        self._times.clear()
        self.highlighter.styles.clear()
        self.n_err = self.n_warn = self.n_info = self.n_debug = self.n_all = 0
        self._rerender()
        self._update_crumbs()

    def action_mark(self) -> None:
        """Insert a visual separator while following a busy stream."""
        marker = Text(f"{'─' * 24} MARK {datetime.now():%H:%M:%S} {'─' * 24}", style="dim")
        self._write(marker, "marker")
