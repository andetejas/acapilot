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


# Source and stream badges at the start of every log line, like the Container Apps portal:
#   "System STS …"  Azure platform event   "  App  OUT …"  container stdout   "  App  ERR …"  stderr
SOURCE_LABEL = {"app": "App", "system": "System"}
SOURCE_STYLE: dict[str, str] = {}
KIND_STYLE: dict[str, str] = {}


def rebuild_styles() -> None:
    """Log badge colours from branding ([theme] app, system, ok, alert, action); updated in place."""
    from . import branding as b
    SOURCE_STYLE.clear()
    SOURCE_STYLE.update({"app": f"bold black on {b.C_APP}", "system": f"bold white on {b.C_SYSTEM}"})
    err = f"bold white on {b.C_ALERT}" if b.ACTIVE_PRESET != "mono" else "bold underline"
    KIND_STYLE.clear()
    KIND_STYLE.update({"OUT": f"bold black on {b.C_OK}", "ERR": err,
                       "STS": f"bold black on {b.C_ACTION}"})


rebuild_styles()
BADGE_WIDTH = 11  # 6 for the source, a space, 3 for the stream, a space


def badge(source: str, kind: str) -> Text:
    """The coloured prefix for one line: source (App/System) and stream (OUT/ERR/STS)."""
    t = Text()
    t.append(f"{SOURCE_LABEL.get(source, 'App'):^6}", style=SOURCE_STYLE.get(source, ""))
    t.append(" ")
    t.append(kind if kind in KIND_STYLE else "OUT", style=KIND_STYLE.get(kind, KIND_STYLE["OUT"]))
    t.append(" ")
    return t


def split_badge(plain: str) -> tuple[str, str, int]:
    """(source, kind, width) of a badge at the start of a plain line, or ("", "", 0) when there is none."""
    label, kind = plain[:6].strip(), plain[7:10]
    source = next((k for k, v in SOURCE_LABEL.items() if v == label), "")
    if source and kind in KIND_STYLE and plain[6:7] == " " and plain[10:11] == " ":
        return source, kind, BADGE_WIDTH
    return "", "", 0


_CRI = re.compile(r"^(stdout|stderr) [FP] ")
_EVENT_ERROR = re.compile(r"fail|back-?off|killed|crash|error|unhealthy", re.I)


def style_event(raw: str) -> tuple[Text, str]:
    """A system event line (JSON with TimeStamp/Type/Reason/Msg) as display text and a level."""
    line = (raw or "").strip()
    ts, reason, msg, kind, replica = "", "", line, "", ""
    if line.startswith("{"):
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            ts = str(obj.get("TimeStamp") or obj.get("timestamp") or "")
            reason = str(obj.get("Reason") or "")
            msg = str(obj.get("Msg") or obj.get("Message") or obj.get("Log") or "")
            kind = str(obj.get("Type") or "")
            replica = str(obj.get("ReplicaName") or "")
    body = ": ".join(x for x in (reason, _ANSI.sub("", msg)) if x) or line
    if replica:
        body += f"  [{replica}]"
    if _EVENT_ERROR.search(f"{reason} {msg}"):
        level = "error"
    elif kind.lower() == "warning":
        level = "warn"
    else:
        level = "info"
    text = Text()
    if ts:
        text.append(format_timestamp(ts) + " ", style="dim")
    colour = LEVEL_STYLE.get(level, "")
    text.append(body, style=colour)
    if reason and colour:
        text.stylize(f"bold {colour}", len(text.plain) - len(body), len(text.plain) - len(body) + len(reason))
    return text, level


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
        return "error" if n >= 50 else "warn" if n >= 40 else "debug" if n <= 20 else "info"
    v = str(value).lower()
    if v.startswith(("debug", "dbug", "trace", "trce", "verbose")):
        return "debug"
    if v.startswith(("err", "fatal", "crit", "panic", "emerg", "alert", "severe", "fail")):
        return "error"
    if v.startswith(("warn", "wrn")):
        return "warn"
    return "info"


def humanize_json(line: str) -> str:
    """'{"level":"error","msg":"x","user":1}' -> 'ERROR x user=1'. Anything that is not a flat-enough JSON object is
    returned unchanged."""
    text = line.strip()
    if not (text.startswith("{") and text.endswith("}")):
        return line
    try:
        obj = json.loads(text)
    except ValueError:
        return line
    if not isinstance(obj, dict) or not obj:
        return line
    level = next((str(obj.pop(k)) for k in _JSON_LEVEL_KEYS if k in obj and not isinstance(obj[k], (dict, list))), "")
    message = next((str(obj.pop(k)) for k in ("msg", "message", "Message", "@m", "@mt", "event", "text") if k in obj
                    and isinstance(obj[k], (str, int, float))), "")
    rest = []
    for key, value in obj.items():
        shown = json.dumps(value, separators=(",", ":"), ensure_ascii=False) if isinstance(value, (dict, list)) \
            else str(value)
        rest.append(f"{key}={shown}" if " " not in shown else f'{key}="{shown}"')
    parts = [p for p in (level.upper(), message, " ".join(rest)) if p]
    return " ".join(parts) if parts else line


class LogStyler:
    """Colours log lines by level: errors red, warnings yellow.

    An explicit level (JSON field, `ERROR` token, .NET `fail:`, logfmt `level=`) wins, so an
    INFO line that mentions "0 errors" stays normal. Stack-trace lines that follow an error
    (Java `at ...`, `Caused by:`, Python tracebacks) stay red too.
    """

    def __init__(self) -> None:
        self.in_error = False
        self.stream = "OUT"   # OUT (stdout) or ERR (stderr) for the line styled last

    def style(self, raw: str) -> tuple[Text, str]:
        line = raw.rstrip("\r\n")
        ts, msg, stream = "", line, ""
        if line.lstrip().startswith("{"):  # ACA stream format: {"TimeStamp": ..., "Log": ...}
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and "Log" in obj:
                    ts, msg = str(obj.get("TimeStamp") or ""), str(obj.get("Log") or "")
                    stream = str(obj.get("Stream") or obj.get("stream") or "")
            except ValueError:
                pass
        msg = _ANSI.sub("", msg.rstrip("\r\n"))
        if not ts and (m := _TS.match(msg)):
            ts, msg = m.group(1), msg[m.end():]
        if m := _CRI.match(msg):  # container runtime format: "<time> stdout F message"
            stream, msg = m.group(1), msg[m.end():]
        self.stream = "ERR" if stream.lower() in ("stderr", "err") else "OUT"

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
        source, kind, offset = split_badge(plain)
        if offset:
            text.stylize(SOURCE_STYLE[source], 0, 6)
            text.stylize(KIND_STYLE[kind], 7, 10)
        ts = _TS.match(plain[offset:])
        start = offset + (ts.end() if ts else 0)
        if ts:
            text.stylize("dim", offset, start)
        style = self.styles.get(plain)
        if not style:
            return
        text.stylize(style, start, len(plain))
        if style in ("red", "yellow"):
            body = plain[start:]
            if m := (_DOTNET.match(body) or _LEVEL_TOKEN.search(body[:100])):
                text.stylize(f"bold {style}", start + m.start(1), start + m.end(1))
