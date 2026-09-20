"""Log level detection and colouring."""
from __future__ import annotations

import json
import re
from datetime import datetime

from rich.highlighter import Highlighter
from rich.text import Text

_TS = re.compile(r"^(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?)\s*")


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")


_DOTNET = re.compile(r"^\s*(trce|dbug|info|warn|fail|crit):")


_LEVEL_TOKEN = re.compile(r"\b(TRACE|DEBUG|INFO|INFORMATION|NOTICE|WARN|WARNING|ERROR|ERR|FATAL|CRITICAL|CRIT|"
                          r"SEVERE|PANIC|Trace|Debug|Info|Information|Warn|Warning|Error|Fatal|Critical)\b")


_KV_LEVEL = re.compile(r"""\b(?:level|lvl|severity|loglevel)["']?\s*[:=]\s*["']?([A-Za-z]+|\d+)""", re.I)


_ERR_WORDS = re.compile(r"\b(?:fatal|panic|critical|severe|error|exception|traceback|unhandled)\b", re.I)


_EXC_NAME = re.compile(r"\w(?:Exception|Error)\b")


_WARN_WORDS = re.compile(r"\b(?:warn|warning)\b", re.I)


_STACK = re.compile(r"^(?:\s+at\s|\s*Caused by:|\s*\.\.\. \d+ more|\s+File \"|\s{2,}\S|Traceback |"
                    r"[\w.$]+(?:Exception|Error)(?::|$))")


_JSON_LEVEL_KEYS = ("level", "lvl", "severity", "loglevel", "levelname", "@l", "@level",
                    "Level", "LogLevel", "Severity", "log.level")


LEVEL_STYLE = {"error": "red", "warn": "yellow"}


def format_timestamp(value: str) -> str:
    """Render stream timestamps in a compact, consistent local-log format."""
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        normalized = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        match = re.match(r"(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)", value)
        return f"{match.group(1)} {match.group(2)}" if match else value


def _level_name(value) -> str:
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        n = int(value)  # pino / bunyan: 50 error, 60 fatal, 40 warn
        return "error" if n >= 50 else "warn" if n >= 40 else "info"
    v = str(value).lower()
    if v.startswith(("err", "fatal", "crit", "panic", "emerg", "alert", "severe", "fail")):
        return "error"
    if v.startswith(("warn", "wrn")):
        return "warn"
    return "info"


class LogStyler:
    """Colours log lines by level: errors red, warnings yellow.

    An explicit level (JSON field, `ERROR` token, .NET `fail:`, logfmt `level=`) wins, so an
    INFO line that mentions "0 errors" stays normal. Stack-trace lines that follow an error
    (Java `at ...`, `Caused by:`, Python tracebacks) stay red too.
    """

    def __init__(self) -> None:
        self.in_error = False

    def style(self, raw: str) -> tuple[Text, str]:
        line = raw.rstrip("\r\n")
        ts, msg = "", line
        if line.lstrip().startswith("{"):  # ACA stream format: {"TimeStamp": ..., "Log": ...}
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and "Log" in obj:
                    ts, msg = str(obj.get("TimeStamp") or ""), str(obj.get("Log") or "")
            except ValueError:
                pass
        msg = _ANSI.sub("", msg.rstrip("\r\n"))
        if not ts and (m := _TS.match(msg)):
            ts, msg = m.group(1), msg[m.end():]

        level, span = self._detect(msg)
        if level != "error" and self.in_error and _STACK.match(msg):
            level = "error"
        self.in_error = level == "error"

        text = Text()
        if ts:
            text.append(format_timestamp(ts) + " ", style="dim")
        colour = LEVEL_STYLE.get(level, "")
        body = Text(msg.replace("\t", "    "), style=colour)
        if span and "\t" in msg[: span[0]]:
            span = None  # offsets shifted by tab expansion
        if span and colour:
            body.stylize(f"bold {colour}", *span)
        text.append_text(body)
        return text, level

    @staticmethod
    def _detect(msg: str):
        stripped = msg.strip()
        if stripped.startswith("{"):
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict):
                    for key in _JSON_LEVEL_KEYS:
                        if key in obj:
                            return _level_name(obj[key]), None
                    if isinstance(obj.get("log"), dict) and obj["log"].get("level"):
                        return _level_name(obj["log"]["level"]), None
            except ValueError:
                pass
        if m := _DOTNET.match(msg):
            return _level_name(m.group(1)), m.span(1)
        if m := _LEVEL_TOKEN.search(msg[:100]):
            return _level_name(m.group(1)), m.span(1)
        if m := _KV_LEVEL.search(msg):
            return _level_name(m.group(1)), m.span(1)
        if _ERR_WORDS.search(msg) or _EXC_NAME.search(msg):
            return "error", None
        if _WARN_WORDS.search(msg):
            return "warn", None
        return "info", None


class LevelHighlighter(Highlighter):
    """Colours lines inside the selectable Log widget, using the level LogStyler worked out."""

    def __init__(self) -> None:
        self.styles: dict[str, str] = {}

    def remember(self, plain: str, style: str) -> None:
        if style:
            if len(self.styles) > 50000:
                self.styles.clear()
            self.styles[plain] = style

    def highlight(self, text: Text) -> None:
        plain = text.plain
        ts = _TS.match(plain)
        start = ts.end() if ts else 0
        if ts:
            text.stylize("dim", 0, start)
        style = self.styles.get(plain)
        if not style:
            return
        text.stylize(style, start, len(plain))
        if style in ("red", "yellow"):
            body = plain[start:]
            if m := (_DOTNET.match(body) or _LEVEL_TOKEN.search(body[:100])):
                text.stylize(f"bold {style}", start + m.start(1), start + m.end(1))
