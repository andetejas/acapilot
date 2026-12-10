"""The compact screen: 4-line header, one-line hints, filters, preview, symbols, tags and dates."""
import asyncio
import struct
from pathlib import Path

from test_ui import type_into, wait_until
from textual.widgets import DataTable, Input

from acapilot.azure import AzureError
from acapilot.branding import LOGO_INNER, LOGO_SUBTITLE, LOGO_TITLE
from acapilot.config import Config
from acapilot.constants import APPS_QUERY, APPS_QUERY_BASIC, PENDING, STYLE, SYMBOL, status_label
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.chrome import render_hints, render_info, render_logo
from acapilot.ui.modals import FilterScreen
from acapilot.util import deployed_text, deployment_badges, image_tag


def run(scenario):
    asyncio.run(scenario())


def make_app(env="", az=None):
    return Acapilot(az or MockAzure(), env, [], 30, 8, "sh", True, "auto", config=Config())


def statuses(table):
    return [str(table.get_row_at(i)[0]).split()[-1] for i in range(table.row_count)]


def list_loaded(app, rows=18):
    """Every row is shown AND every status is read: statuses arrive after the rows (fetch_statuses)."""
    screen = app.screen
    table = screen.query_one("#apps", DataTable)
    return (table.row_count == rows and bool(screen._loaded_at) and not screen._busy_since
            and screen.pending == 0 and PENDING not in statuses(table)
            and all(a.status != PENDING for a in screen._status_targets()))


def test_header_and_hints_are_compact():
    rows = [(f"Label {i}", f"value {i}", "") for i in range(8)]
    assert len(render_info(rows, 120).plain.splitlines()) == 4, "eight rows fit in the 4-line header"
    hints = render_hints((("enter", "Open"), ("w", "Why?"), ("l", "Logs"), ("d", "Describe")), width=40)
    assert hints.cell_len <= 40 and hints.plain.endswith("<?> More"), "extra hints move to the help screen"


def test_branding_logo_and_windows_icon_assets():
    logo = render_logo(False)
    assert LOGO_TITLE in logo.plain and LOGO_SUBTITLE in logo.plain
    assert "☁" in logo.plain and all(len(line) == LOGO_INNER + 4 for line in logo.plain.splitlines())

    icon_path = Path(__file__).parents[1] / "assets" / "acapilot.ico"
    icon = icon_path.read_bytes()
    reserved, image_type, count = struct.unpack_from("<HHH", icon)
    dimensions = [struct.unpack_from("<BB", icon, 6 + 16 * i) for i in range(count)]
    assert (reserved, image_type) == (0, 1)
    assert [width or 256 for width, _ in dimensions] == [16, 24, 32, 48, 64, 128, 256]
    assert all((height or 256) == (width or 256) for width, height in dimensions)
    for i in range(count):
        _, _, _, _, _, _, length, offset = struct.unpack_from("<BBBBHHII", icon, 6 + 16 * i)
        assert icon[offset : offset + 8] == b"\x89PNG\r\n\x1a\n" and length > 8
        png_width, png_height = struct.unpack_from(">II", icon, offset + 16)
        assert (png_width, png_height) == (dimensions[i][0] or 256, dimensions[i][1] or 256)


def test_status_symbols_tags_and_dates():
    assert status_label("FAILED") == "✖ FAILED" and len(set(SYMBOL.values())) == len(SYMBOL)
    assert STYLE["DEPLOYING"] != STYLE["REV-FAIL"], "no two problem states share a colour"
    assert image_tag("acr.io/team/ms-billing:1.0.109849", "ms-billing") == "1.0.109849"
    assert image_tag("acr.io/team/shared-base:2", "ms-billing") == "shared-base:2"
    text = deployed_text("2026-09-22T05:44:00Z")
    assert "ago · 22 Sep 11:14" in text, "relative age first, then the IST time"
    badges = deployment_badges(["alex.lee@example.com", "alex.lee@example.com", "GitHub Actions",
                               "managed identity"])
    assert badges["alex.lee@example.com"] == "Alex"
    assert badges["GitHub Actions"] == "CI" and badges["managed identity"] == "MI"


def test_hints_fit_wide_and_narrow_footer_widths():
    hints = (("enter", "Open"), ("w", "Why?"), ("c", "Compare"), ("l", "Logs"), ("d", "Describe"),
             ("R", "Restart"), ("/", "Search"), ("f", "Filters"))
    for width in (180, 80, 40):
        rendered = render_hints(hints, width)
        assert rendered.cell_len <= width
        assert rendered.plain.endswith("<?> More") if width >= 16 else rendered.plain == "<?>"


def test_environment_column_only_when_several_environments():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 40)) as pilot:
            assert await wait_until(pilot, lambda: list_loaded(app)), "apps never fully loaded"
            screen, table = app.screen, app.screen.query_one("#apps", DataTable)
            assert "env" in screen._columns and len(table.columns) == 8
            await pilot.press("3")              # one environment
            assert await wait_until(pilot, lambda: "env" not in screen._columns and table.row_count == 6)
            assert "env" not in screen._columns and len(table.columns) == 7
            assert table.row_count == 6 and statuses(table)
            await pilot.press("0")              # all again
            assert await wait_until(pilot, lambda: "env" in screen._columns)
            assert "env" in screen._columns
    run(scenario)


def test_filters_search_and_clear():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 40)) as pilot:
            assert await wait_until(pilot, lambda: list_loaded(app)), "apps never fully loaded"
            screen, table = app.screen, app.screen.query_one("#apps", DataTable)
            assert screen.query_one("#filter", Input).display, "the search box is always visible"
            screen._filters_chosen({"status": "FAILED", "env_type": "", "region": ""})
            assert set(statuses(table)) == {"FAILED"}
            screen._filters_chosen({"status": "", "env_type": "Express", "region": ""})
            assert table.row_count == 6 and all(screen.by_id[k.value].env_type == "Express" for k in table.rows)
            screen._filters_chosen({"status": "", "env_type": "", "region": "westeurope"})
            assert table.row_count == 6
            await pilot.press("F")
            assert await wait_until(pilot, lambda: table.row_count == 18)
            assert table.row_count == 18 and not (screen.status_filter or screen.type_filter or screen.region_filter)
            await pilot.press("p")
            assert await wait_until(pilot, lambda: 0 < table.row_count < 18)
            assert "UP" not in statuses(table) and "DEPLOYING" not in statuses(table)
            await pilot.press("p", "slash")
            assert await wait_until(pilot, lambda: screen.query_one("#filter", Input).has_focus)
            await type_into(pilot, "#filter", "109014")        # search matches the image tag too
            assert await wait_until(pilot, lambda: screen.query_one("#filter", Input).value == "109014"
                                    and table.row_count == 1)
            assert table.row_count == 1
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: table.row_count == 18 and table.has_focus)
            assert table.row_count == 18 and table.has_focus
            await pilot.press("f")
            assert await wait_until(pilot, lambda: isinstance(app.screen, FilterScreen))
            assert isinstance(app.screen, FilterScreen)
            await pilot.press("escape")
    run(scenario)


def test_preview_shows_the_selected_app_and_why():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(180, 40)) as pilot:
            assert await wait_until(pilot, lambda: list_loaded(app)), "apps never fully loaded"
            screen, table = app.screen, app.screen.query_one("#apps", DataTable)
            row = next(i for i, s in enumerate(statuses(table)) if s == "REV-FAIL")
            table.move_cursor(row=row)
            assert await wait_until(pilot, lambda: screen.by_id[screen._selected_id()].name
                                    in str(screen.query_one("#preview").render()))
            text = str(screen.query_one("#preview").render())
            name = screen.by_id[screen._selected_id()].name
            assert name in text and "Workload profiles" in text and "never became ready" in text
            await pilot.press("v")
            assert await wait_until(pilot, lambda: not screen.query_one("#preview").display)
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
            assert await wait_until(pilot, lambda: list_loaded(app)), "apps never fully loaded"
            assert az.queries[:2] == [APPS_QUERY, APPS_QUERY_BASIC]
            assert app.screen.query_one("#apps", DataTable).row_count == 18
    run(scenario)


def test_deployed_by_badges_are_three_or_four_readable_letters():
    badges = deployment_badges(["alex.lee@example.com", "Alex.Lee@example.com", "alex.king@example.com",
                                "sam.rivera@example.com", "tejas.ande@example.com", "z.alex.long@example.com",
                                "pipeline (service principal 4b427351)", "managed identity id-deploy", ""])
    assert badges["sam.rivera@example.com"] == "Sam" and badges["tejas.ande@example.com"] == "Teja"
    assert badges["alex.lee@example.com"] == badges["Alex.Lee@example.com"] == "AleL", "same person, same label"
    assert badges["alex.king@example.com"] == "AleK" and badges["z.alex.long@example.com"] == "AlLo"
    assert badges["pipeline (service principal 4b427351)"] == "CI" and badges[""] == "-"
    assert all(len(b) <= 4 for b in badges.values())


def test_tag_and_app_grow_into_free_room_but_never_past_note_minimum():
    from acapilot.ui.columns import grown_widths
    base = {"status": 13, "env": 24, "name": 30, "replicas": 8, "image": 24, "deployed": 22, "deployer": 5,
            "detail": 0}
    wanted = ("status", "env", "name", "replicas", "image", "deployed", "deployer", "detail")
    wide = grown_widths(220, wanted, base, {"name": 40, "image": 50})
    assert wide["image"] == 50 and wide["name"] == 40
    tight = grown_widths(170, wanted, base, {"name": 40, "image": 50})
    assert tight["image"] == 36 and tight["name"] == 30                  # 12 spare cells: TAG first, APP gets none
    used = sum(tight[k] + 2 for k in wanted if k != "detail")
    assert 170 - 6 - used >= 12                                          # NOTE keeps its minimum
    assert grown_widths(140, wanted, base, {"name": 40, "image": 50}) == base   # no room: unchanged
    assert grown_widths(300, wanted, base, {"name": 99, "image": 99})["image"] == 56   # capped
    assert image_tag("acr.io/team/MS-Billing:1.0.1", "ms-billing") == "1.0.1"
