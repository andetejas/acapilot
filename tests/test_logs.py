"""Log level detection across the formats real apps produce."""
import json

import pytest

from acapilot.logs import LogStyler

CASES = [
    ("2026-01-01T00:00:00Z INFO batch finished with 0 errors", "info"),
    ("2026-01-01T00:00:00Z ERROR payment failed", "error"),
    ("java.lang.NullPointerException: null", "error"),
    ('{"level":"error","msg":"x"}', "error"),
    ('{"level":"info","msg":"retry after error"}', "info"),
    ('{"level":50,"msg":"x"}', "error"),
    ('{"level":30,"msg":"x"}', "info"),
    ('{"@l":"Error","@mt":"x"}', "error"),
    ("fail: Microsoft.AspNetCore[1] boom", "error"),
    ("warn: Microsoft.AspNetCore[1] hmm", "warn"),
    ("time=1 level=error msg=boom", "error"),
    ("panic: runtime error: index out of range", "error"),
    ("Traceback (most recent call last):", "error"),
    ("ValueError: bad", "error"),
    ("TypeError: Cannot read properties of undefined", "error"),
    ("WARN slow query", "warn"),
    ("writing to stderr stream", "info"),
    ("a terror movie", "info"),
]


@pytest.mark.parametrize("line, level", CASES)
def test_levels(line, level):
    assert LogStyler().style(line)[1] == level


def test_stack_frames_inherit_error_level():
    styler = LogStyler()
    assert styler.style("ERROR boom")[1] == "error"
    assert styler.style("\tat com.x.Foo.bar(Foo.java:1)")[1] == "error"
    assert styler.style("INFO back to normal")[1] == "info"
    assert styler.style("\tat com.x.Foo.bar(Foo.java:1)")[1] == "info"


def test_aca_stream_wrapper_is_unwrapped():
    raw = json.dumps({"TimeStamp": "2026-01-01T00:00:00Z", "Log": "ERROR db down"})
    text, level = LogStyler().style(raw)
    assert level == "error"
    assert text.plain.startswith("2026-01-01 00:00:00")
    assert "TimeStamp" not in text.plain


def test_ansi_escapes_are_stripped():
    text, _ = LogStyler().style("\x1b[31mred text\x1b[0m")
    assert text.plain.strip() == "red text"


def test_tabs_expand_so_columns_line_up():
    text, _ = LogStyler().style("\tat com.x.Foo")
    assert "\t" not in text.plain


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        ("2026-09-20T08:01:45.1754858+00:00", "2026-09-20 08:01:45"),
        ("2026-09-20T08:01:45Z", "2026-09-20 08:01:45"),
    ],
)
def test_timestamps_are_compact(timestamp, expected):
    text, _ = LogStyler().style(json.dumps({"TimeStamp": timestamp, "Log": "INFO ready"}))
    assert text.plain == f"{expected} INFO ready"


def test_stream_badges_and_event_styling():
    from acapilot.logs import badge, split_badge, style_event
    styler = LogStyler()
    styler.style(json.dumps({"TimeStamp": "2026-09-23T07:55:28Z", "Log": "boom", "Stream": "stderr"}))
    assert styler.stream == "ERR"
    text, _ = styler.style("2026-09-23T07:55:28Z stdout F INFO ready")
    assert styler.stream == "OUT" and text.plain.endswith("INFO ready")
    styler.style("2026-09-23T07:55:28Z stderr F oops")
    assert styler.stream == "ERR"
    assert badge("system", "STS").plain == "System STS " and badge("app", "OUT").plain == " App   OUT "
    assert split_badge("System STS Pulling image") == ("system", "STS", 11)
    assert split_badge("plain line") == ("", "", 0)
    event = json.dumps({"TimeStamp": "2026-09-23T07:55:28Z", "Type": "Warning", "Reason": "ProbeFailed",
                        "Msg": "Probe of StartUp failed", "ReplicaName": "r1"})
    text, level = style_event(event)
    assert text.plain == "2026-09-23 07:55:28 ProbeFailed: Probe of StartUp failed  [r1]" and level == "error"
    assert style_event(json.dumps({"Type": "Normal", "Reason": "RevisionReady", "Msg": "ok"}))[1] == "info"
    assert style_event(json.dumps({"Type": "Warning", "Reason": "ScaleDelayed", "Msg": "slow"}))[1] == "warn"
