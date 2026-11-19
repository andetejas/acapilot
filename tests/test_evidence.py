"""Time-aware log evidence: parsing, windows, error groups, deployment correlation and the session buffer."""
import json
from datetime import datetime, timezone

from acapilot import evidence as ev
from acapilot.diagnose import HIGH, LOW, MEDIUM, analyze
from acapilot.models import AppInfo


def t(hh, mm, day=21):
    return datetime(2026, 9, day, hh, mm, tzinfo=timezone.utc)


def line(hh, mm, msg, replica="r1"):
    return ev.LogLine(t(hh, mm), msg, replica)


def app_info(status="UNHEALTHY"):
    a = AppInfo(id="/subscriptions/s/resourceGroups/rg/providers/Microsoft.App/containerApps/app", name="app",
                env="dev", rg="rg", sub="s", location="westeurope", prov="Succeeded", running="Running",
                latest="app--v2", ready="app--v2", fqdn="", event_stream="")
    a.status = status
    return a


def rev(created):
    return {"name": "app--v2", "properties": {"active": True, "replicas": 1, "createdTime": created,
                                              "healthState": "Healthy", "runningState": "Running"}}


def test_parse_line_reads_stream_json_and_plain_text():
    js = ev.parse_line(json.dumps({"TimeStamp": "2026-09-21T08:00:01.1234567Z", "Log": "ERROR boom"}), "r1")
    assert js.ts == datetime(2026, 9, 21, 8, 0, 1, 123456, tzinfo=timezone.utc) and js.message == "ERROR boom"
    plain = ev.parse_line("2026-09-21 13:30:00+05:30 WARN slow")
    assert plain.ts == t(8, 0)
    assert ev.parse_line("no time here").ts is None


def test_errors_group_by_shape_with_counts_and_first_last():
    lines = [line(8, m, f"ERROR Timeout after {3000 + m}ms calling 10.0.0.{m}:8080 request {m}", f"r{m % 2}")
             for m in range(10)]
    lines += [line(8, 30, "INFO  batch finished with 0 errors"), line(8, 31, "ERROR connection refused")]
    window = ev.window_of(lines)
    groups = ev.group_errors(lines, window)
    assert groups[0].count == 10 and groups[0].first == t(8, 0) and groups[0].last == t(8, 9)
    assert groups[0].replicas == {"r0", "r1"} and groups[0].window_start == t(8, 0)
    assert len(groups) == 2                         # "0 errors" is not an error
    assert "×10" in groups[0].describe()


def test_after_deployment_only_when_the_window_reaches_back_past_it():
    lines = [line(9, m, "ERROR timeout") for m in range(5)]
    before_window = [line(7, 0, "INFO start")] + lines
    deployed = t(8, 0)
    covered = ev.group_errors(before_window, ev.window_of(before_window))[0]
    assert ev.after_deployment(covered, deployed) is True            # window starts 07:00, errors from 09:00
    too_short = ev.group_errors(lines, ev.window_of(lines))[0]
    assert ev.after_deployment(too_short, deployed) is None          # window starts after the deployment
    early = [line(7, 30, "ERROR timeout")] + lines
    assert ev.after_deployment(ev.group_errors(early, ev.window_of(early))[0], deployed) is False
    untimed = [ev.LogLine(None, "ERROR timeout")]
    assert ev.after_deployment(ev.group_errors(untimed, ev.window_of(untimed))[0], deployed) is None


def test_window_description_is_honest():
    lines = [line(8, m, "x", f"r{m % 3}") for m in range(6)]
    assert ev.window_of(lines).describe() == "last 6 lines from 3 replicas, since 21 Sep 13:30 IST"
    assert "time unknown" in ev.window_of([ev.LogLine(None, "x")]).describe()
    assert ev.window_of([]).describe() == "no log lines could be read"


def test_session_buffer_appends_only_new_lines():
    buf = ev.SessionBuffer(max_lines=100)
    assert buf.add("r1", ["a", "b", "c"]) == 3
    assert buf.add("r1", ["b", "c", "d", "e"]) == 2          # overlap b,c
    assert buf.add("r1", ["c", "d"]) == 0                    # nothing new
    assert buf.add("r1", ["x", "y"]) == 2                    # no overlap: a gap, appended
    assert [ln.message for ln in buf.lines()] == ["a", "b", "c", "d", "e", "x", "y"]
    small = ev.SessionBuffer(max_lines=3)
    small.add("r1", ["1", "2", "3", "4"])
    assert [ln.message for ln in small.lines()] == ["2", "3", "4"]    # bounded, oldest dropped
    store = {}
    assert ev.buffer_for(store, "app") is ev.buffer_for(store, "app")


def test_diagnosis_shows_counts_window_and_confidence():
    raw = [line(8, m, f"ERROR Timeout after 30000ms calling pricing {m}", f"r{m % 2}") for m in range(60)]
    window = ev.window_of(raw)
    groups = ev.group_errors(raw, window)
    findings = analyze(app_info(), {}, [rev("2026-09-20T08:00:00Z")], {"app--v2": []},
                       log_window=window, error_groups=groups)
    console = next(f for f in findings if f.category == "console")
    assert console.evidence[0].startswith("×60")
    assert "last 60 lines from 2 replicas" in console.detail
    assert "cannot show whether these errors started" in console.detail   # deployed before the window
    assert console.confidence == MEDIUM                                    # 60 timed lines: a strong window

    few = [line(6, 30, "INFO  started")] + raw[:5]    # the window reaches back past the deployment
    small = analyze(app_info(), {}, [rev("2026-09-21T07:00:00Z")], {"app--v2": []},
                    log_window=ev.window_of(few), error_groups=ev.group_errors(few, ev.window_of(few)))
    console = next(f for f in small if f.category == "console")
    assert console.confidence == LOW
    assert "first appears after revision app--v2" in console.detail


def test_azure_state_findings_are_high_confidence():
    a = app_info("REV-FAIL")
    a.latest, a.ready = "app--v3", "app--v2"
    findings = analyze(a, {}, [rev("2026-09-21T07:00:00Z")], {"app--v2": []})
    assert next(f for f in findings if f.category == "rev-fail").confidence == HIGH


def test_log_tails_reads_all_replicas_with_one_token_call(monkeypatch):
    from types import SimpleNamespace

    from acapilot import azure as azure_mod
    from acapilot.azure import AzureClient, AzureError

    az = AzureClient.__new__(AzureClient)
    az.log_mode, az._http = "auto", None
    calls = []
    az._call = lambda method, url, **kw: calls.append(url) or SimpleNamespace(json=lambda: {"properties": {
        "token": "t"}})
    opened = []

    def fake_open(session, url, token, container, tail, fmt):
        opened.append(url)
        if "r2" in url:
            raise AzureError("404 replica gone")
        return iter([f"{container}-line1", f"{container}-line2"]), lambda: None
    monkeypatch.setattr(AzureClient, "_open_rest_stream", staticmethod(fake_open))
    monkeypatch.setattr(AzureClient, "_az_recent", staticmethod(
        lambda *a, **kw: (_ for _ in ()).throw(AzureError("az not installed"))))
    monkeypatch.setattr(azure_mod.shutil, "which", lambda name: None)
    targets = [("v1", "r1", "api", "https://x/r1/logstream"), ("v1", "r2", "api", "https://x/r2/logstream"),
               ("v1", "r3", "worker", "https://x/r3/logstream")]
    lines, errors = az.log_tails(app_info(), targets)
    token_calls = [url for url in calls if "getAuthToken" in url]       # (Log Analytics lookups are other calls)
    assert len(token_calls) == 1 and token_calls[0].endswith("getAuthToken?api-version=" + azure_mod.API)
    assert lines[("v1", "r1", "api")] == ["api-line1", "api-line2"]
    assert lines[("v1", "r3", "worker")] == ["worker-line1", "worker-line2"]
    assert lines[("v1", "r2", "api")] == [] and "replica gone" in errors[("v1", "r2", "api")]
    assert all(url.endswith("?follow=false") for url in opened)


def test_w_on_a_failing_app_shows_grouped_errors_from_all_replicas_and_keeps_history():
    import asyncio

    from test_ui import wait_until
    from textual.widgets import DataTable

    from acapilot.config import Config
    from acapilot.mock import MockAzure
    from acapilot.ui.app import Acapilot
    from acapilot.ui.diagnose import DiagnoseScreen

    def apps_ready(app):
        screen = app.screen
        return (bool(getattr(screen, "all_apps", None)) and screen._loaded_at and not screen._busy_since
                and screen.pending == 0)

    def console_finding(screen):
        return next((f for f in getattr(screen, "findings", []) if f.category == "console"), None)

    async def scenario():
        app = Acapilot(MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: apps_ready(app)), "apps never loaded"
            screen = app.screen
            table = screen.query_one("#apps", DataTable)
            sick = next(a for a in screen._visible() if app.az.scenario.get(a.id) == "unhealthy")
            table.move_cursor(row=table.get_row_index(sick.id))
            await pilot.press("w")
            assert await wait_until(pilot, lambda: isinstance(app.screen, DiagnoseScreen)
                                    and console_finding(app.screen) and app.screen.checked), "diagnosis never finished"
            diag = app.screen
            assert isinstance(diag, DiagnoseScreen)
            console = next(f for f in diag.findings if f.category == "console")
            assert console.evidence[0].startswith("×") and "Timeout after" in console.evidence[0]
            assert console.confidence in (MEDIUM, LOW)
            assert "logs: last" in diag.checked
            buffer = app.log_buffers[sick.id]
            before = len(buffer.lines())
            diag.poll_logs()                       # same tails again: merged, nothing duplicated
            assert await wait_until(pilot, lambda: buffer.rounds >= 2
                                    and "History collected in memory" in console_finding(diag).detail), \
                "the log poll never finished"
            assert len(buffer.lines()) == before and buffer.rounds == 2
            assert "History collected in memory" in next(f for f in diag.findings if f.category == "console").detail
    asyncio.run(scenario())
