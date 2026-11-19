import asyncio

from test_ui import wait_until
from textual.widgets import DataTable, Static

from acapilot import config, insights
from acapilot.config import Config
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.insights import InsightsScreen
from acapilot.util import deployment_badges

SP = "1a2b3c4d-0000-4000-8000-00000000abcd"
NAMES = {"1a2b3c4d": "ADO billing release"}
LABEL = "ADO billing release (pipeline 1a2b3c4d)"


def test_matching_by_full_id_prefix_and_case():
    assert insights.pipeline_name({SP.upper(): "A"}, SP) == "A"
    assert insights.pipeline_name({SP: "A"}, SP.upper()) == "A"
    assert insights.pipeline_name({"1A2B3C4D": "A"}, SP) == "A"
    assert insights.pipeline_name({"1a2b3c4d": "A"}, "1a2b3c4d") == "A"
    assert insights.pipeline_name({"ffffffff": "A"}, SP) == ""
    assert insights.pipeline_name(None, SP) == ""
    assert insights.pipeline_name({"1a2b3c4d": ""}, SP) == ""


def test_who_is_uses_the_map_and_falls_back():
    assert insights.who_is(SP, {"idtyp": "app"}, NAMES) == (LABEL, "pipeline")
    assert insights.who_is(SP, None) == ("pipeline (service principal 1a2b3c4d)", "pipeline")
    assert insights.who_is(SP, None, {"99999999": "x"})[0].startswith("pipeline (service principal")
    assert insights.who_is("sam@example.com", None, NAMES) == ("sam@example.com", "user")


def test_parse_activity_and_last_deployer_with_names():
    events = MockAzure().activity("/x/containerApps/a")
    changes = insights.parse_activity(events, NAMES)
    assert LABEL in [c.who for c in changes]
    assert insights.last_deployer(changes) == LABEL
    assert insights.last_deployer(insights.parse_activity(events)).startswith("pipeline (service principal")


def test_tag_translation():
    assert insights.translate_deployer(SP, NAMES) == LABEL
    assert insights.translate_deployer("1A2B3C4D", NAMES) == LABEL
    assert insights.translate_deployer("sam@example.com", NAMES) == "sam@example.com"
    assert insights.translate_deployer("cafe0000", NAMES) == "cafe0000"


def test_badge_stays_ci():
    assert deployment_badges([LABEL]) == {LABEL: "CI"}


def test_config_load_check_and_junk(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(f'[pipelines]\n1a2b3c4d = "ADO billing release"\n"{SP}" = "Full"\n', encoding="utf-8")
    cfg = config.load(str(path))
    assert cfg.pipelines == {"1a2b3c4d": "ADO billing release", SP: "Full"} and cfg.note == ""
    path.write_text('[pipelines]\nnothex = "x"\n1a2b3c4d = ""\nabcdef12 = 5\n', encoding="utf-8")
    cfg = config.load(str(path))
    assert cfg.pipelines == {"nothex": "x"} and "nothex" in cfg.note and "needs a name" in cfg.note
    path.write_text('pipelines = "oops"\n', encoding="utf-8")
    cfg = config.load(str(path))
    assert cfg.pipelines == {} and "pipelines" in cfg.note
    assert config.pipeline_issues(None) == [] and config.pipeline_issues({"1a2b3c4d": "ok", SP: "ok"}) == []
    assert len(config.pipeline_issues({"abc": ""})) == 2


def _app(az=None):
    return Acapilot(az or MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config(pipelines=dict(NAMES)))


def test_changes_screen_shows_the_mapped_name():
    async def scenario():
        app = _app()
        async with app.run_test(size=(180, 44)) as pilot:
            assert await wait_until(pilot, lambda: getattr(app.screen, "_loaded_at", 0)), "apps never loaded"
            await pilot.press("m")
            assert await wait_until(pilot, lambda: isinstance(app.screen, InsightsScreen)
                                    and app.screen._activity_loaded), "activity log never loaded"
            screen = app.screen
            assert isinstance(screen, InsightsScreen)
            table = screen.query_one("#changes", DataTable)
            who = [str(table.get_row_at(i)[1]) for i in range(table.row_count)]
            assert LABEL in who
    asyncio.run(scenario())


def test_preview_shows_the_mapped_name_from_activity_log_and_tag():
    class Untagged(MockAzure):
        def __init__(self):
            super().__init__()
            for row in self.rows:
                row["deployedBy"] = ""

    async def scenario():
        app = _app(Untagged())
        async with app.run_test(size=(200, 44)) as pilot:
            assert await wait_until(pilot, lambda: getattr(app.screen, "_loaded_at", 0)), "apps never loaded"
            screen = app.screen

            def fill():
                screen._fill_deployers()
                return any(a.deployed_by for a in screen.all_apps)
            assert await wait_until(pilot, fill), "activity log never filled BY"
            filled = [a for a in screen.all_apps if a.deployed_by]
            assert filled and filled[0].deployed_by == LABEL
            screen._update_preview()
            assert await wait_until(pilot, lambda: LABEL in str(screen.query_one("#preview", Static).render()))
            assert LABEL in str(screen.query_one("#preview", Static).render())
    asyncio.run(scenario())


def test_tagged_app_with_a_mapped_id_is_translated():
    class Tagged(MockAzure):
        def __init__(self):
            super().__init__()
            for row in self.rows:
                row["deployedBy"] = SP.upper()

    async def scenario():
        app = _app(Tagged())
        async with app.run_test(size=(180, 44)) as pilot:
            assert await wait_until(pilot, lambda: getattr(app.screen, "_loaded_at", 0)), "apps never loaded"
            assert {a.deployed_by for a in app.screen.all_apps} == {LABEL}
    asyncio.run(scenario())
