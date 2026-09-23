"""The compact screen: 4-line header, one-line hints, filters, preview, symbols, tags and dates."""
import asyncio

from textual.widgets import DataTable, Input

from acapilot.azure import AzureError
from acapilot.config import Config
from acapilot.constants import APPS_QUERY, APPS_QUERY_BASIC, STYLE, SYMBOL, status_label
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.chrome import render_hints, render_info
from acapilot.ui.modals import FilterScreen
from acapilot.util import deployed_text, image_tag


def run(scenario):
    asyncio.run(scenario())


def make_app(env="", az=None):
    return Acapilot(az or MockAzure(), env, [], 30, 8, "sh", True, "auto", config=Config())


def statuses(table):
    return [str(table.get_row_at(i)[0]).split()[-1] for i in range(table.row_count)]


def test_header_and_hints_are_compact():
    rows = [(f"Label {i}", f"value {i}", "") for i in range(8)]
    assert len(render_info(rows, 120).plain.splitlines()) == 4, "eight rows fit in the 4-line header"
    hints = render_hints((("enter", "Open"), ("w", "Why?"), ("l", "Logs"), ("d", "Describe")), width=40)
    assert hints.cell_len <= 40 and hints.plain.endswith("<?> All keys"), "extra hints move to the help screen"


def test_status_symbols_tags_and_dates():
    assert status_label("FAILED") == "✖ FAILED" and len(set(SYMBOL.values())) == len(SYMBOL)
    assert STYLE["DEPLOYING"] != STYLE["REV-FAIL"], "no two problem states share a colour"
    assert image_tag("acr.io/team/ms-billing:1.0.109849", "ms-billing") == "1.0.109849"
    assert image_tag("acr.io/team/shared-base:2", "ms-billing") == "shared-base:2"
    text = deployed_text("2026-09-22T05:44:00Z")
    assert "ago · 22 Sep 11:14" in text, "relative age first, then the IST time"


def test_environment_column_only_when_several_environments():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 40)) as pilot:
            await pilot.pause(2.0)
            screen, table = app.screen, app.screen.query_one("#apps", DataTable)
            assert "env" in screen._columns and len(table.columns) == 7
            await pilot.press("3")              # one environment
            await pilot.pause(0.6)
            assert "env" not in screen._columns and len(table.columns) == 6
            assert table.row_count == 6 and statuses(table)
            await pilot.press("0")              # all again
            await pilot.pause(0.6)
            assert "env" in screen._columns
    run(scenario)


def test_filters_search_and_clear():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 40)) as pilot:
            await pilot.pause(2.0)
            screen, table = app.screen, app.screen.query_one("#apps", DataTable)
            assert screen.query_one("#filter", Input).display, "the search box is always visible"
            screen._filters_chosen({"status": "FAILED", "env_type": "", "region": ""})
            assert set(statuses(table)) == {"FAILED"}
            screen._filters_chosen({"status": "", "env_type": "Express", "region": ""})
            assert table.row_count == 6 and all(screen.by_id[k.value].env_type == "Express" for k in table.rows)
            screen._filters_chosen({"status": "", "env_type": "", "region": "westeurope"})
            assert table.row_count == 6
            await pilot.press("F")
            await pilot.pause(0.5)
            assert table.row_count == 18 and not (screen.status_filter or screen.type_filter or screen.region_filter)
            await pilot.press("p")
            await pilot.pause(0.5)
            assert "UP" not in statuses(table) and "DEPLOYING" not in statuses(table)
            await pilot.press("p", "slash")
            await pilot.press(*"109014")        # search matches the image tag too
            await pilot.pause(0.8)
            assert table.row_count == 1
            await pilot.press("escape")
            await pilot.pause(0.5)
            assert table.row_count == 18 and table.has_focus
            await pilot.press("f")
            await pilot.pause(0.4)
            assert isinstance(app.screen, FilterScreen)
            await pilot.press("escape")
    run(scenario)


def test_preview_shows_the_selected_app_and_why():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 40)) as pilot:
            await pilot.pause(2.0)
            screen, table = app.screen, app.screen.query_one("#apps", DataTable)
            row = next(i for i, s in enumerate(statuses(table)) if s == "REV-FAIL")
            table.move_cursor(row=row)
            await pilot.pause(0.3)
            text = str(screen.query_one("#preview").render())
            name = screen.by_id[screen._selected_id()].name
            assert name in text and "Workload profiles" in text and "never became ready" in text
            await pilot.press("v")
            await pilot.pause(0.2)
            assert not screen.query_one("#preview").display
            await pilot.press("v")
            assert screen.query_one("#preview").display
    run(scenario)


def test_list_falls_back_when_azure_rejects_the_environment_join():
    class NoJoin(MockAzure):
        queries = []

        def graph(self, query, subs):
            self.queries.append(query)
            if "join" in query:
                raise AzureError("400 BadRequest: join is not supported")
            return super().graph(query, subs)

    async def scenario():
        az = NoJoin()
        app = make_app(az=az)
        async with app.run_test(size=(180, 40)) as pilot:
            await pilot.pause(2.0)
            assert az.queries[:2] == [APPS_QUERY, APPS_QUERY_BASIC]
            assert app.screen.query_one("#apps", DataTable).row_count == 18
    run(scenario)
