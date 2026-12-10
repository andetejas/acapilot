"""Hang report: when the screen stops responding, write what acapilot itself was doing.

A thread outside the UI checks a heartbeat the UI sets a few times a second. When the heartbeat is older than the
threshold (3 seconds), the screen is stuck, and the thread writes ``stall-<time>.log`` next to the crash logs:

- where every thread of acapilot was (stack frames only: file, line, function and source line, no variable values),
- the last Azure calls acapilot made, with names and ids scrubbed,
- a few facts about the screen (which screen, how many apps, calls and throttling).

It never records log lines or data from your container apps. It samples again after 10 seconds if the hang goes on,
and adds a line when the screen recovers. Text goes through the same secret masking as crash logs.
Set ACAPILOT_NO_WATCHDOG=1 to turn it off, or ACAPILOT_STALL_SECONDS to change the 3 seconds.
"""
from __future__ import annotations

import os
import platform
import re
import sys
import threading
import time
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path

from .crash import crash_dir, redact

KEEP = 10
THRESHOLD = 3.0
SECOND_SAMPLE = 10.0

# The last Azure calls, always kept in memory (a few hundred bytes each): (clock time, method, path, status, seconds).
RECENT_CALLS: deque = deque(maxlen=40)
_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
_NAMED = re.compile(r"/(resourceGroups|containerApps|managedEnvironments|revisions|replicas|workspaces|"
                    r"containers|subscriptions)/[^/?]+", re.I)


def scrub_url(url: str) -> str:
    """'/subscriptions/<guid>/resourceGroups/rg/.../containerApps/billing' keeps its shape with <n> for every name,
    so the report says which kind of call it was, not which app."""
    text = (url or "").split("?")[0]
    text = re.sub(r"^https?://[^/]+", "", text)
    text = _NAMED.sub(lambda m: f"/{m.group(1)}/<n>", text)
    return _GUID.sub("<id>", text)[:160]


def note_call(method: str, url: str, status, seconds: float) -> None:
    RECENT_CALLS.append((time.strftime("%H:%M:%S"), method, scrub_url(url), str(status), round(seconds, 2)))


def enabled() -> bool:
    return os.environ.get("ACAPILOT_NO_WATCHDOG", "") in ("", "0")


def threshold() -> float:
    try:
        return max(0.5, float(os.environ.get("ACAPILOT_STALL_SECONDS", "") or THRESHOLD))
    except ValueError:
        return THRESHOLD


def _thread_dump(main_ident: int | None) -> list[str]:
    names = {t.ident: t.name for t in threading.enumerate()}
    lines = []
    frames = sys._current_frames()
    me = threading.get_ident()
    for ident, frame in sorted(frames.items(), key=lambda kv: kv[0] != main_ident):
        if ident == me:
            continue   # the watchdog itself
        label = "UI thread (the screen)" if ident == main_ident else f"thread {names.get(ident, ident)}"
        lines.append(f"--- {label}")
        lines += [line.rstrip() for line in traceback.format_stack(frame)[-14:]]
        lines.append("")
    return lines


class Watchdog:
    def __init__(self, folder: Path | None = None, limit: float | None = None, context=None, on_report=None,
                 poll: float = 0.5) -> None:
        self.folder, self.limit, self.poll = folder, limit or threshold(), poll
        self.context = context or (lambda: {})         # extra facts, called from the watchdog thread
        self.on_report = on_report                      # called with (path, seconds) once the screen recovers
        self._beat = time.monotonic()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._main = threading.main_thread().ident
        self._path: Path | None = None
        self._stalled_since: float | None = None
        self._second_done = False

    # ---- called by the UI
    def beat(self) -> None:
        self._beat = time.monotonic()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="acapilot-watchdog", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # ---- the watchdog thread
    def _run(self) -> None:
        while not self._stop.wait(self.poll):
            late = time.monotonic() - self._beat
            if late >= self.limit and self._stalled_since is None:
                self._stalled_since = self._beat
                self._write_first(late)
            elif self._stalled_since is not None:
                if late < self.limit:
                    self._recovered()
                elif late >= SECOND_SAMPLE and not self._second_done:
                    self._second_done = True
                    self._append([f"--- still stuck after {late:.0f} s: second sample", *_thread_dump(self._main)])

    def _write_first(self, late: float) -> None:
        from . import __version__
        folder = self.folder or crash_dir()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self._path = folder / f"stall-{datetime.now():%Y%m%d-%H%M%S}.log"
            head = [f"acapilot {__version__} stall report",
                    f"time: {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}",
                    f"python: {sys.version.split()[0]} ({'exe' if getattr(sys, 'frozen', False) else 'source'})",
                    f"os: {platform.platform()}",
                    f"the screen had not answered for {late:.1f} s when this was written (limit {self.limit:g} s)"]
            try:
                head += [f"{key}: {value}" for key, value in self.context().items()]
            except Exception as exc:   # the facts are optional: never lose the report because of them
                head.append(f"(screen facts unavailable: {type(exc).__name__})")
            calls = [f"  {t} {m} {p} -> {s} in {sec}s" for t, m, p, s, sec in list(RECENT_CALLS)[-15:]]
            body = head + ["", "Last Azure calls (names and ids removed):", *(calls or ["  none yet"]), "",
                           "Where acapilot was (stack frames only):", *_thread_dump(self._main)]
            self._path.write_text(redact("\n".join(body)), encoding="utf-8")
            self._prune(folder)
        except OSError:
            self._path = None

    def _append(self, lines: list[str]) -> None:
        if self._path is None:
            return
        try:
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(redact("\n".join(lines)) + "\n")
        except OSError:
            pass

    def _recovered(self) -> None:
        seconds = time.monotonic() - (self._stalled_since or time.monotonic())
        self._append([f"recovered: the screen answered again after about {seconds:.1f} s"])
        path, self._stalled_since, self._second_done = self._path, None, False
        if self.on_report and path is not None:
            try:
                self.on_report(path, seconds)
            except Exception:
                pass

    @staticmethod
    def _prune(folder: Path) -> None:
        files = sorted(folder.glob("stall-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[KEEP:]:
            try:
                old.unlink()
            except OSError:
                pass
