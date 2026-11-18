from datetime import datetime

import pytest

from acapilot import logs
from acapilot.logreport import build_markdown
from acapilot.ui import logsearch as ls


def test_query_text_and_regex():
    q = ls.parse_query("Err")
    assert q.spans("an error, ERR!") == [(3, 6), (10, 13)]
    r = ls.parse_query("re:5\\d\\d")
    assert r.spans("got 503 then 404 then 500") == [(4, 7), (22, 25)]
    assert ls.parse_query("").spans("x") == [] and ls.parse_query("re:").text == ""
    with pytest.raises(ValueError):
        ls.parse_query("re:(")


def test_matching_lines_and_step_wrap():
    lines = ["a", "boom", "c", "boom again", "d"]
    hits = ls.matching_lines(ls.parse_query("boom"), lines)
    assert hits == [1, 3]
    assert ls.step(hits, 0) == 0 and ls.step(hits, 1) == 1 and ls.step(hits, 3) == 0   # wraps forward
    assert ls.step(hits, 3, forward=False) == 0 and ls.step(hits, 1, forward=False) == 1   # wraps back
    assert ls.step([], 0) is None


def test_clock_and_nearest_index():
    assert ls.parse_clock("14:30") == (14, 30) and ls.parse_clock("0905") == (9, 5) and ls.parse_clock("9:05") == (9, 5)
    assert ls.parse_clock("25:00") is None and ls.parse_clock("abc") is None and ls.parse_clock("") is None
    t = [None, datetime(2026, 1, 1, 9, 0), datetime(2026, 1, 1, 9, 30), None, datetime(2026, 1, 1, 10, 15)]
    assert ls.nearest_index(t, (9, 15)) == 2 and ls.nearest_index(t, (23, 0)) == 4
    assert ls.nearest_index([None, None], (1, 0)) is None


def test_humanize_json():
    assert logs.humanize_json('{"level":"error","msg":"boom","user":1}') == "ERROR boom user=1"
    assert logs.humanize_json('{"msg":"hi","ctx":{"a":1}}') == 'hi ctx={"a":1}'
    assert logs.humanize_json("plain text") == "plain text"
    assert logs.humanize_json("{not json}") == "{not json}"
    assert logs.humanize_json("{}") == "{}"


def test_debug_level_detected():
    assert logs._level_name("DEBUG") == "debug" and logs._level_name("trace") == "debug"
    assert logs._level_name(20) == "debug" and logs._level_name(30) == "info" and logs._level_name("error") == "error"


def test_markdown_report_is_masked_by_default():
    text = build_markdown(app="billing-api", env="demo-aca-dev", revision="r1", source="Log Analytics, ~2-5 min delay",
                          counts={"error": 2}, filters=["errors only"],
                          lines=["ok", "password=hunter2 failed", "``` fence"])
    assert "hunter2" not in text and "password=***" in text and "'''" in text
    assert "Masked: yes" in text and "billing-api" in text and "errors only" in text
    raw = build_markdown(app="a", env="e", lines=["password=hunter2"], mask=False)
    assert "hunter2" in raw and "NO - review" in raw
