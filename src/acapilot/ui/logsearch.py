"""Log search and time jump helpers (pure functions, no widgets)."""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Query:
    text: str
    regex: re.Pattern | None = None   # None: plain case-insensitive text

    def spans(self, line: str) -> list[tuple[int, int]]:
        """(start, end) of every match in `line`."""
        if not self.text:
            return []
        if self.regex is not None:
            return [(m.start(), m.end()) for m in self.regex.finditer(line) if m.end() > m.start()]
        lowered, needle, found, at = line.lower(), self.text.lower(), [], 0
        while (at := lowered.find(needle, at)) != -1:
            found.append((at, at + len(needle)))
            at += len(needle)
        return found


def parse_query(raw: str) -> Query:
    """'text' -> case-insensitive text; 're:pattern' -> regex. Raises ValueError with a readable message."""
    raw = raw or ""
    if raw.startswith("re:"):
        pattern = raw[3:]
        if not pattern:
            return Query("")
        try:
            return Query(pattern, re.compile(pattern, re.IGNORECASE))
        except re.error as exc:
            raise ValueError(f"Not a valid regular expression: {exc}") from exc
    return Query(raw)


def matching_lines(query: Query, lines: Sequence[str]) -> list[int]:
    """Indexes of the lines that match."""
    return [i for i, line in enumerate(lines) if query.spans(line)] if query.text else []


def step(matches: Sequence[int], current: int, forward: bool = True) -> int | None:
    """Position (0-based, in `matches`) of the next/previous match relative to line `current`; wraps around."""
    if not matches:
        return None
    if forward:
        for pos, index in enumerate(matches):
            if index > current:
                return pos
        return 0
    for pos in range(len(matches) - 1, -1, -1):
        if matches[pos] < current:
            return pos
    return len(matches) - 1


def parse_clock(text: str) -> tuple[int, int] | None:
    """'14:30', '9:05', '1430' -> (hour, minute); anything else None."""
    m = re.fullmatch(r"\s*(\d{1,2})[:.]?(\d{2})\s*", text or "")
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    return (hour, minute) if hour < 24 and minute < 60 else None


def nearest_index(times: Sequence[datetime | None], clock: tuple[int, int]) -> int | None:
    """Index of the first line at or after HH:MM (same clock as the times), else the last timed line."""
    timed = [(i, t) for i, t in enumerate(times) if t is not None]
    if not timed:
        return None
    target = clock[0] * 60 + clock[1]
    for i, t in timed:
        if t.hour * 60 + t.minute >= target:
            return i
    return timed[-1][0]
