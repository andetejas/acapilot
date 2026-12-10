"""Metrics charts, the activity log ("who changed what") and how the screens use them."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from test_ui import wait_until
from textual.widgets import DataTable, Static

from acapilot import insights
from acapilot.azure import AzureClient
from acapilot.config import Config
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.insights import InsightsScreen


def metric(name, aggregation, values, start=0):
    return {"name": {"value": name}, "timeseries": [{"data": [
        {"timeStamp": f"2026-10-15T10:{start + i:02d}:00Z", aggregation: v} for i, v in enumerate(values)]}]}


# ---- parsing and charts ---------------------------------------------------------------------------------------
def test_metrics_are_parsed_with_the_right_aggregation():
    doc = {"value": [metric("UsageNanoCores", "average", [1e8, 3e8]), metric("Requests", "total", [10, None, 30]),
                     metric("WorkingSetBytes", "average", [512 * 2**20]), metric("SomethingElse", "average", [1])]}
    series = insights.parse_metrics(doc)
    assert set(series) == {"cpu", "requests", "memory"}
    assert series["cpu"].last == 3e8 and insights.human(series["cpu"].last, "cores") == "0.30 cores"
    assert series["requests"].total == 40 and insights.headline(series["requests"]) == "40 total"
    assert insights.human(series["memory"].last, "bytes") == "512 MiB"


def test_sparkline_scales_resamples_and_keeps_spikes():
    assert insights.sparkline([0, 1, 2, 3, 4, 5, 6, 7]) == "▁▂▃▄▅▆▇█"
    assert insights.sparkline([5, 5, 5]) == "▄▄▄" and insights.sparkline([0, 0]) == "▁▁"
    assert insights.sparkline([1, None, 1]) == "▄ ▄"
    long = [0] * 99 + [100]
    assert insights.sparkline(long, 10)[-1] == "█" and len(insights.sparkline(long, 10)) == 10
    assert insights.sparkline([]) == ""


def test_human_units():
    assert insights.human(1500, "ms") == "1.5 s" and insights.human(85, "ms") == "85 ms"
    assert insights.human(2 * 1024**3, "bytes") == "2.0 GiB" and insights.human(5e6, "cores") == "5 mcores"
    assert insights.human(2600, "count") == "2.6k" and insights.human(None, "count") == "–"


# ---- activity log ---------------------------------------------------------------------------------------------
def event(op, caller, status, when, correlation, claims=None):
    return {"operationName": {"value": op}, "status": {"value": status}, "caller": caller,
            "eventTimestamp": when, "correlationId": correlation, "claims": claims or {}}


def test_activity_becomes_one_change_per_operation_newest_first():
    sp = "1a2b3c4d-0000-4000-8000-00000000abcd"
    changes = insights.parse_activity([
        event("Microsoft.App/containerApps/write", sp, "Started", "2026-10-14T08:00:00Z", "c2", {"idtyp": "app"}),
        event("Microsoft.App/containerApps/write", sp, "Succeeded", "2026-10-14T08:00:30Z", "c2", {"idtyp": "app"}),
        event("Microsoft.App/containerApps/revisions/restart/action", "sam@example.com", "Failed",
              "2026-10-15T09:00:00Z", "c3"),
        event("Microsoft.App/containerApps/write", "alex.lee@example.com", "Succeeded", "2026-10-01T08:00:00Z", "c1"),
        event("Microsoft.Resources/tags/write", "x@example.com", "Succeeded", "2026-10-15T10:00:00Z", "c4"),
        event("Microsoft.App/containerApps/write", "mi", "Succeeded", "2026-10-02T08:00:00Z", "c5",
              {"xms_mirid": "/subscriptions/s/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id-deploy"}),
    ])
    assert [c.what for c in changes] == ["restarted a revision", "updated", "updated", "updated"]
    assert changes[0].status == "failed" and changes[0].who == "sam@example.com"
    assert changes[1].kind == "pipeline" and changes[1].who.startswith("pipeline (service principal 1a2b3c4d")
    assert changes[2].who == "managed identity id-deploy" and changes[2].kind == "identity"
    assert insights.last_deployer(changes) == changes[1].who
    assert changes[1].when_text() == "14 Oct 13:30 IST"


def test_pipelines_and_identities_get_ci_and_mi_badges():
    from acapilot.util import deployment_badges
    badges = deployment_badges(["pipeline (service principal 1a2b3c4d)", "managed identity id-deploy",
                                "alex.lee@example.com"])
    assert list(badges.values()) == ["CI", "MI", "Alex"]


def test_activity_filter_targets_one_app_for_90_days():
    text = insights.activity_filter("/subscriptions/s/x/app", now=datetime(2026, 10, 15, tzinfo=timezone.utc))
    assert text == "eventTimestamp ge '2026-07-18T00:00:00Z' and resourceUri eq '/subscriptions/s/x/app'"


# ---- Azure calls ----------------------------------------------------------------------------------------------
def fake_client(pages):
    az = AzureClient.__new__(AzureClient)
    calls = []

    def call(method, url, **kw):
        calls.append((url, kw.get("params")))
        return SimpleNamespace(json=lambda: pages[len(calls) - 1])
    az._call = call
    return az, calls


def test_metrics_asks_for_all_six_metrics_in_one_call():
    az, calls = fake_client([{"value": []}])
    az.metrics("/subscriptions/s/resourceGroups/rg/providers/Microsoft.App/containerApps/a", "6h")
    url, params = calls[0]
    assert url.endswith("/containerApps/a/providers/Microsoft.Insights/metrics")
    assert params["metricnames"] == insights.METRIC_NAMES and params["timespan"] == "PT6H"
    assert params["interval"] == "PT5M" and len(calls) == 1


def test_activity_follows_next_links_but_stops_after_three_pages():
    pages = [{"value": [{"n": i}], "nextLink": f"https://next/{i}"} for i in range(5)]
    az, calls = fake_client(pages)
    events = az.activity("/subscriptions/sub1/resourceGroups/rg/providers/Microsoft.App/containerApps/a")
    assert len(events) == 3 and len(calls) == 3
    assert "/subscriptions/sub1/providers/Microsoft.Insights/eventtypes/management/values" in calls[0][0]
    assert "resourceUri eq" in calls[0][1]["$filter"] and calls[1] == ("https://next/0", None)


# ---- screens --------------------------------------------------------------------------------------------------
def make_app(az=None):
    return Acapilot(az or MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config())


def apps_ready(app):
    """The apps screen finished a whole refresh: list read, every status read, no worker running."""
    screen = app.screen
    return (bool(getattr(screen, "all_apps", None)) and screen._loaded_at and not screen._busy_since
            and screen.pending == 0)


def test_m_opens_metrics_and_changes_and_1_2_3_switch_the_window():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 44)) as pilot:
            assert await wait_until(pilot, lambda: apps_ready(app)), "apps never loaded"
            await pilot.press("m")
            assert await wait_until(pilot, lambda: isinstance(app.screen, InsightsScreen)
                                    and app.screen._activity_loaded and app.screen.series), "metrics never loaded"
            screen = app.screen
            assert isinstance(screen, InsightsScreen)
            charts = str(screen.query_one("#charts", Static).render())
            assert "CPU" in charts and "Requests" in charts and ("▁" in charts or "█" in charts)
            table = screen.query_one("#changes", DataTable)
            rows = [str(table.get_row_at(i)[2]) for i in range(table.row_count)]
            assert rows == ["restarted a revision", "updated", "updated"]
            await pilot.press("3")
            assert await wait_until(pilot, lambda: screen.window == "24h")
            assert screen.window == "24h" and "24h" in str(screen.query_one("#frame").border_subtitle)
            await pilot.press("escape")
    asyncio.run(scenario())


def test_the_preview_shows_the_last_hour_after_resting_on_an_app():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 44)) as pilot:
            assert await wait_until(pilot, lambda: apps_ready(app)), "apps never loaded"
            screen = app.screen
            screen.INSIGHTS_DELAY = 0.1
            await pilot.press("down")
            assert await wait_until(pilot, lambda: "Last hour" in str(screen.query_one("#preview", Static).render())), \
                "metrics preview never shown"
            preview = str(screen.query_one("#preview", Static).render())
            assert "Last hour" in preview and "CPU" in preview and "<m> more" in preview
    asyncio.run(scenario())


def test_apps_without_a_deployed_by_tag_get_it_from_the_activity_log():
    class Untagged(MockAzure):
        def __init__(self):
            super().__init__()
            for row in self.rows:
                row["deployedBy"] = ""

    async def scenario():
        app = make_app(Untagged())
        async with app.run_test(size=(180, 44)) as pilot:
            assert await wait_until(pilot, lambda: apps_ready(app)), "apps never loaded"
            screen = app.screen
            for count in (1, 2, 3):       # one activity-log read at a time: wait for each before the next
                screen._fill_deployers()
                assert await wait_until(pilot, lambda n=count: len(screen._deployer_tried) == n and not
                                        screen._deployer_flight.since), "an activity-log read never finished"
            assert len(screen._deployer_tried) == 3
            assert await wait_until(pilot, lambda: all(screen.by_id[i].deployed_by for i in screen._deployer_tried)), \
                "activity-log reads never finished"
            filled = [a for a in screen.all_apps if a.deployed_by]
            assert filled and all(a.deployed_by_source == "activity log" for a in filled)
            assert filled[0].deployed_by.startswith("pipeline (service principal")
            loaded_at = screen._loaded_at
            screen.load()                     # a refresh (no tag) keeps what the activity log said
            assert await wait_until(pilot, lambda: screen._loaded_at > loaded_at and apps_ready(app)), \
                "the refresh never finished"
            assert screen.by_id[filled[0].id].deployed_by == filled[0].deployed_by
    asyncio.run(scenario())
