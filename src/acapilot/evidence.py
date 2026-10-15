"""Log evidence that knows its own limits.

Live log tails only reach back a few hundred lines per replica, so every claim made from them must say which
window it covers. This module is pure (no Azure calls):

- `parse_line` turns a raw line into (timestamp, message, replica);
- `Window` describes what was read ("last 600 lines from 2 replicas, since 10:42 IST");
- `group_errors` folds similar error lines into groups with a count and first/last time;
- `after_deployment` says whether errors started after a deployment, or None when the window cannot tell;
- `SessionBuffer` keeps what was read during this session in memory (never on disk), so history builds up
  while an investigation is open.
"""
from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .masking import redact
from .util import IST

_ISO = re.compile(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:?\d{2})?")
_ERROR = re.compile(r"[a-z](error|exception)\b|"   # Java/.NET class names: OutOfMemoryError, IOException
                    r"\b(error|exception|fatal|critical|panic|traceback|fail(ed|ure|s)?|refused|timed? ?out|"
                    r"unreachable|denied|unauthori[sz]ed|forbidden|oom|killed)\b|\blevel\W+(error|fatal|50|60)\b",
                    re.I)
_NOT_ERROR = re.compile(r"\b(0 errors|no errors?|errors?=0|failures?=0)\b", re.I)
_STACK = re.compile(r"^\s+(at |File \"|\.\.\. \d+ more)")
_VARIABLE = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
    (re.compile(r"\b\d{1,3}(\.\d{1,3}){3}(:\d+)?\b"), "<ip>"),
    (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{12,}\b", re.I), "<hex>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ][\d:.]+(Z|[+-][\d:]+)?"), "<time>"),
    (re.compile(r"\"[^\"]{1,80}\"|'[^']{1,80}'"), "<str>"),
    (re.compile(r"\b\d+(\.\d+)?(ms|s|m)?\b"), "<n>"),
]

STRONG_WINDOW = 50  # timestamped lines needed before log-only evidence is worth more than LOW confidence


def parse_time(text: str | None) -> datetime | None:
    """ISO 8601 text -> an aware UTC datetime, or None."""
    m = _ISO.search(text or "")
    if not m:
        return None
    base, frac, zone = m.group(1).replace(" ", "T"), (m.group(2) or "")[:7], m.group(3) or "Z"
    zone = "+00:00" if zone == "Z" else (zone if ":" in zone else f"{zone[:3]}:{zone[3:]}")
    try:
        return datetime.fromisoformat(base + frac + zone).astimezone(timezone.utc)
    except ValueError:
        return None


@dataclass
class LogLine:
    ts: datetime | None
    message: str
    replica: str = ""


def parse_line(raw: str, replica: str = "") -> LogLine:
    """A line from the Container Apps log stream ({"TimeStamp": ..., "Log": ...}) or plain text."""
    text = (raw or "").strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            ts = parse_time(str(obj.get("TimeStamp") or obj.get("timestamp") or obj.get("time") or ""))
            msg = obj.get("Log") if "Log" in obj else obj.get("msg") or obj.get("message") or text
            return LogLine(ts, str(msg).rstrip(), replica)
    ts = parse_time(text[:40])
    return LogLine(ts, text, replica)


def is_error(message: str) -> bool:
    return bool(_ERROR.search(message or "")) and not _NOT_ERROR.search(message) and not _STACK.match(message)


def ist(moment: datetime | None) -> str:
    return moment.astimezone(IST).strftime("%d %b %H:%M") if moment else "?"


@dataclass
class Window:
    """What a set of log lines covers."""
    lines: int = 0
    replicas: int = 0
    timed: int = 0
    start: datetime | None = None
    end: datetime | None = None
    session_since: datetime | None = None  # when this session started collecting, when history was merged

    @property
    def strong(self) -> bool:
        return self.timed >= STRONG_WINDOW

    def describe(self) -> str:
        if not self.lines:
            return "no log lines could be read"
        text = f"last {self.lines} line{'s' if self.lines != 1 else ''}"
        if self.replicas > 1:
            text += f" from {self.replicas} replicas"
        if self.start:
            text += f", since {ist(self.start)} IST"
        else:
            text += ", time unknown (lines have no timestamps)"
        return text


def window_of(lines: list[LogLine], session_since: datetime | None = None) -> Window:
    times = [ln.ts for ln in lines if ln.ts]
    return Window(lines=len(lines), replicas=len({ln.replica for ln in lines}), timed=len(times),
                  start=min(times) if times else None, end=max(times) if times else None,
                  session_since=session_since)


def signature(message: str) -> str:
    """The shape of an error line with the variable parts replaced, so repeats group together."""
    text = " ".join((message or "").split())[:240]
    for pattern, token in _VARIABLE:
        text = pattern.sub(token, text)
    return text[:160].lower()


@dataclass
class ErrorGroup:
    signature: str
    sample: str
    count: int = 0
    first: datetime | None = None
    last: datetime | None = None
    replicas: set = field(default_factory=set)
    window_start: datetime | None = None  # start of the window this group was counted in

    def describe(self) -> str:
        where = f", {len(self.replicas)} replicas" if len(self.replicas) > 1 else ""
        when = f" (first {ist(self.first)}, last {ist(self.last)} IST{where})" if self.first else \
            (f" ({len(self.replicas)} replicas)" if where else "")
        sample = redact(" ".join(self.sample.split()))
        sample = sample if len(sample) <= 140 else sample[:139] + "…"
        return f"×{self.count}  {sample}{when}"


def group_errors(lines: list[LogLine], window: Window | None = None, limit: int = 8) -> list[ErrorGroup]:
    """Error lines folded by signature, most frequent first."""
    groups: dict[str, ErrorGroup] = {}
    start = window.start if window else None
    for ln in lines:
        if not is_error(ln.message):
            continue
        key = signature(ln.message)
        g = groups.get(key)
        if g is None:
            g = groups[key] = ErrorGroup(key, ln.message, window_start=start)
        g.count += 1
        g.sample = ln.message  # keep the latest example
        g.replicas.add(ln.replica)
        if ln.ts:
            g.first = ln.ts if not g.first or ln.ts < g.first else g.first
            g.last = ln.ts if not g.last or ln.ts > g.last else g.last
    return sorted(groups.values(), key=lambda g: (-g.count, g.signature))[:limit]


def after_deployment(group: ErrorGroup, deployed_at: datetime | None) -> bool | None:
    """True/False when the window proves it; None when it cannot (no times, or the window starts after the
    deployment, so earlier occurrences may simply not have been read)."""
    if not deployed_at or not group.first or not group.window_start:
        return None
    if group.window_start >= deployed_at:
        return None
    return group.first >= deployed_at


def newest_revision(revisions: list) -> tuple[str, datetime | None]:
    """(name, created time) of the most recently created revision: the latest deployment."""
    best: tuple[str, datetime | None] = ("", None)
    for rev in revisions or []:
        created = parse_time(str((rev.get("properties") or {}).get("createdTime") or ""))
        if created and (best[1] is None or created > best[1]):
            best = (str(rev.get("name") or ""), created)
    return best


class SessionBuffer:
    """Log lines read during this session for one app, in memory only, per replica.

    Each read returns the last N lines of a replica, which mostly overlap the previous read. `add` appends only
    the new part, found by matching the end of what is stored with the start of the new read, so it works for
    lines without timestamps too.
    """

    def __init__(self, max_lines: int = 3000) -> None:
        self.max_lines = max_lines
        self.replicas: dict[str, deque] = {}
        self.since: datetime | None = None
        self.reads = 0    # replica reads merged
        self.rounds = 0   # investigation reads (one covers all replicas); history exists from the second one

    def add(self, replica: str, raw_lines: list[str], now: datetime | None = None) -> int:
        """Merge one read; returns how many lines were new."""
        self.reads += 1
        self.since = self.since or now or datetime.now(timezone.utc)
        stored = self.replicas.setdefault(replica, deque(maxlen=self.max_lines))
        new = [x for x in raw_lines if x and x.strip()]
        if not stored:
            stored.extend(new)
            return len(new)
        old = list(stored)[-len(new):] if new else []
        overlap = 0
        for k in range(min(len(old), len(new)), 0, -1):
            if old[-k:] == new[:k]:
                overlap = k
                break
        if overlap == 0 and new and _contains(list(stored), new):
            return 0  # nothing new: the read is entirely inside what is stored
        fresh = new[overlap:]
        stored.extend(fresh)
        return len(fresh)

    def lines(self) -> list[LogLine]:
        out = [parse_line(raw, replica) for replica, stored in self.replicas.items() for raw in stored]
        return out

    def clear(self) -> None:
        self.replicas.clear()
        self.since = None
        self.reads = self.rounds = 0


def _contains(old: list[str], new: list[str]) -> bool:
    n = len(new)
    return any(old[i:i + n] == new for i in range(0, len(old) - n + 1))


def buffer_for(store: dict, app_id: str) -> SessionBuffer:
    """The session buffer for an app, created on first use. `store` lives on the running app (memory only)."""
    if app_id not in store:
        store[app_id] = SessionBuffer()
    return store[app_id]
