"""Azure's own diagnostics (detectors) next to acapilot's findings."""
import asyncio
from types import SimpleNamespace

import pytest
from test_ui import wait_until
from textual.widgets import DataTable, Static

from acapilot import detectors as dt
from acapilot import glyphs
from acapilot.azure import AzureClient, AzureError, ThrottledError
from acapilot.config import Config
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.diagnose import DiagnoseScreen, detector_text, read_detectors

APP = "/subscriptions/s1/resourceGroups/rg/providers/Microsoft.App/containerApps/web"


def doc(ident="d1", name="Startup", status=None, rows=None, category="Availability", description="About it"):
    props = {"metadata": {"id": ident, "name": name, "category": category, "description": description}}
    if status is not None:
        props["status"] = {"statusId": status, "message": "from status"}
    if rows is not None:
        props["dataset"] = [{"table": {"columns": [{"columnName": "Status"}, {"columnName": "Message"}],
                                       "rows": rows}, "renderingProperties": {"type": 7}}]
    return {"id": f"{APP}/detectors/{ident}", "name": ident, "properties": props}


# ---- parsing --------------------------------------------------------------------------------------------------
def test_status_ids_and_words_map_to_five_verdicts():
    assert [dt.status_of(i) for i in range(5)] == ["critical", "warning", "info", "ok", "unknown"]
    assert dt.status_of("Critical") == "critical" and dt.status_of("Success") == "ok" and dt.status_of("1") == "warning"
    assert dt.status_of(None) == "unknown" and dt.status_of("???") == "unknown" and dt.status_of(True) == "unknown"


def test_insight_table_gives_status_summary_and_details():
    d = dt.parse_detector(doc(rows=[["Success", "fine"], ["Warning", "memory is high"], ["Critical", "crash loop"],
                                    ["Info", "note"]]))
    assert (d.id, d.name, d.category, d.status) == ("d1", "Startup", "Availability", "critical")
    assert d.summary == "crash loop" and "memory is high" in d.details and "crash loop" not in d.details


def test_top_level_status_is_used_and_description_is_the_fallback_detail():
    d = dt.parse_detector(doc(status=3))
    assert d.status == "ok" and d.summary == "from status" and d.details == "About it"


def test_parsing_is_defensive():
    d = dt.parse_detector({"NAME": "x", "Properties": {"Metadata": {"NAME": "Pretty"}, "DataSet": "junk"}})
    assert (d.id, d.name, d.status) == ("x", "Pretty", "unknown")
    for bad in ({}, {"properties": None}, {"properties": {"dataset": [None, {"table": 5}, {"table": {"rows": [1]}}]}}):
        assert dt.parse_detector(bad).status == "unknown"
    assert dt.parse_detector({"id": f"{APP}/detectors/abc"}).id == "abc"
    assert dt.parse_detector_list(None) == [] and dt.parse_detector_list({"value": [1, doc()]})[0].id == "d1"
    assert len(dt.parse_detector_list([doc("a"), doc("b")])) == 2


def test_numeric_status_rows_and_string_rendering_type():
    item = {"properties": {"metadata": {"id": "n"}, "dataset": [{
        "table": {"columns": ["Status", "Message"], "rows": [[1, "slow"]]},
        "renderingProperties": {"type": "Insights"}}]}}
    d = dt.parse_detector(item)
    assert d.status == "warning" and d.summary == "slow"


def test_sorting_worst_and_headline():
    ds = [dt.Detector("a", "A", status="ok"), dt.Detector("b", "B", status="warning"),
          dt.Detector("c", "C", status="critical"), dt.Detector("d", "D", status="info")]
    assert [d.id for d in dt.sort_detectors(ds)] == ["c", "b", "d", "a"]
    assert dt.worst(ds) == "critical" and dt.worst([]) == ""
    assert dt.headline(ds) == "Azure: 1 critical, 1 warning"
    assert dt.headline(ds[:1]) == "Azure: all clear" and dt.headline([]) == "Azure: no detectors"


# ---- Azure calls ----------------------------------------------------------------------------------------------
def client(handler):
    az = AzureClient.__new__(AzureClient)
    calls = []

    def call(method, url, **kw):
        calls.append((method, url, kw.get("params")))
        return SimpleNamespace(json=lambda: handler(url))
    az._call = call
    return az, calls


def test_list_then_read_each_detector():
    def handler(url):
        return {"value": [{"name": "a"}, {"name": "b"}, {"name": "c"}]} if url.endswith("/detectors") \
            else doc(url.rsplit("/", 1)[1])
    az, calls = client(handler)
    docs = az.diagnostic_detectors(APP, max_detectors=2)
    assert sorted(d["name"] for d in docs) == ["a", "b"]
    assert calls[0][:2] == ("GET", f"https://management.azure.com{APP}/detectors")
    assert calls[0][2] == {"api-version": "2024-03-01"}
    assert {c[1].rsplit("/", 1)[1] for c in calls[1:]} == {"a", "b"} and all(c[0] == "GET" for c in calls)


def test_one_failing_detector_is_skipped():
    def handler(url):
        if url.endswith("/detectors"):
            return {"value": [{"name": "a"}, {"name": "b"}]}
        raise AzureError("nope") if url.endswith("/a") else None
    az = AzureClient.__new__(AzureClient)

    def call(method, url, **kw):
        if url.endswith("/detectors"):
            return SimpleNamespace(json=lambda: {"value": [{"name": "a"}, {"name": "b"}]})
        if url.endswith("/a"):
            raise AzureError("boom")
        return SimpleNamespace(json=lambda: doc("b"))
    az._call = call
    assert [d["name"] for d in az.diagnostic_detectors(APP)] == ["b"]


def test_a_failing_list_raises_a_plain_error_after_trying_the_preview_version():
    az = AzureClient.__new__(AzureClient)
    seen = []

    def call(method, url, **kw):
        seen.append(kw["params"]["api-version"])
        raise AzureError("not found")
    az._call = call
    with pytest.raises(AzureError, match="Azure diagnostics are not available for this app: not found"):
        az.diagnostic_detectors(APP)
    assert seen == ["2024-03-01", "2025-02-02-preview"]


def test_throttling_stops_quietly_with_what_was_read():
    az = AzureClient.__new__(AzureClient)
    reads = []

    def call(method, url, **kw):
        if url.endswith("/detectors"):
            return SimpleNamespace(json=lambda: {"value": [{"name": f"d{i}"} for i in range(10)]})
        reads.append(url)
        raise ThrottledError("429")
    az._call = call
    assert az.diagnostic_detectors(APP) == []
    assert len(reads) < 10


# ---- screen and report ----------------------------------------------------------------------------------------
def test_mock_detectors_parse_to_colours():
    ds = read_detectors(MockAzure(), APP)
    assert [d.status for d in ds] == ["critical", "warning", "ok", "ok"]
    assert ds[0].name == "Container startup failures"


def test_section_text_and_unavailable_line():
    text = detector_text(read_detectors(MockAzure(), APP))
    plain = text.plain
    assert "Azure diagnostics" in plain and "Container startup failures" in plain and "High memory usage" in plain
    assert all(glyphs.drawable(ch) for ch in plain)
    assert detector_text(None).plain == ""
    assert "Azure diagnostics unavailable: no access" in detector_text(None, "no access").plain


def test_every_status_symbol_is_drawable():
    for symbol in dt.SYMBOL.values():
        assert glyphs.drawable(symbol), symbol


def apps_ready(app):
    screen = app.screen
    return (bool(getattr(screen, "all_apps", None)) and screen._loaded_at and not screen._busy_since
            and screen.pending == 0)


def diagnosed(screen):
    """Both reads are in: acapilot's findings and Azure's detectors (or why they could not be read)."""
    return (isinstance(screen, DiagnoseScreen) and bool(screen.findings)
            and (screen.detectors is not None or bool(screen.detector_error)))


def open_diagnose(app, pilot):
    async def go():
        assert await wait_until(pilot, lambda: apps_ready(app)), "apps never loaded"
        screen = app.screen
        table = screen.query_one("#apps", DataTable)
        sick = next(a for a in screen._visible() if app.az.scenario.get(a.id) == "unhealthy")
        table.move_cursor(row=table.get_row_index(sick.id))
        await pilot.press("w")
        assert await wait_until(pilot, lambda: diagnosed(app.screen)), "diagnosis never finished"
        return app.screen
    return go()


def test_the_diagnose_screen_shows_azure_verdicts_and_copies_them():
    async def scenario():
        app = Acapilot(MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 50)) as pilot:
            screen = await open_diagnose(app, pilot)
            assert isinstance(screen, DiagnoseScreen)
            shown = str(screen.query_one("#diag", Static).render())
            assert "Azure diagnostics" in shown and "Container startup failures" in shown
            assert "Azure: 1 critical, 1 warning" in str(screen.query_one("#frame").border_subtitle)
            assert screen.findings                      # acapilot's own verdict is still there
            report = screen.report()
            assert "Azure diagnostics (1 critical, 1 warning)" in report
            assert "[CRITICAL] Container startup failures" in report and "[OK] Scaling" in report
    asyncio.run(scenario())


def test_the_screen_survives_a_failed_azure_read():
    class NoDiagnostics(MockAzure):
        def diagnostic_detectors(self, app_id, max_detectors=12):
            raise AzureError("Azure diagnostics are not available for this app: 403")

    async def scenario():
        app = Acapilot(NoDiagnostics(), "", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 50)) as pilot:
            screen = await open_diagnose(app, pilot)
            shown = str(screen.query_one("#diag", Static).render())
            assert "Azure diagnostics unavailable" in shown and screen.findings
            assert "Azure diagnostics unavailable" in screen.report()
    asyncio.run(scenario())


def test_the_report_is_redacted():
    class Leaky(MockAzure):
        def diagnostic_detectors(self, app_id, max_detectors=12):
            return [doc("x", "Leak", rows=[["Critical", "password=hunter2 in settings"]])]

    async def scenario():
        app = Acapilot(Leaky(), "", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 50)) as pilot:
            screen = await open_diagnose(app, pilot)
            assert "hunter2" not in screen.report() and "password=***" in screen.report()
    asyncio.run(scenario())
