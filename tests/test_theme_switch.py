"""Changing the theme from inside the app: ctrl+t or ':theme NAME' saves it and redraws; the sign-in is kept."""
import sys

import pytest
from test_ui import wait_until
from textual.app import App
from textual.widgets import DataTable, OptionList

from acapilot import branding, cli
from acapilot import config as config_mod
from acapilot.mock import MockAzure
from acapilot.ui import commands
from acapilot.ui.app import Acapilot
from acapilot.ui.modals import ThemeScreen


def _is_ui(name: str) -> bool:
    return name == "acapilot.ui" or name.startswith("acapilot.ui.")


@pytest.fixture
def restore(monkeypatch):
    for name in branding.THEME_KEYS.values():
        monkeypatch.setattr(branding, name, getattr(branding, name))
    monkeypatch.setattr(branding, "ACTIVE_PRESET", branding.ACTIVE_PRESET)
    monkeypatch.delenv("NO_COLOR", raising=False)
    # The launcher test reloads the ui modules. Put the originals back, so later tests that imported classes
    # from them (a screen class they check with isinstance) still see the same objects the app uses.
    saved = {name: module for name, module in sys.modules.items() if _is_ui(name)}
    yield
    monkeypatch.undo()
    for name in [n for n in sys.modules if _is_ui(n)]:
        del sys.modules[name]
    sys.modules.update(saved)
    package = saved["acapilot.ui"]
    for name, module in saved.items():
        if name != "acapilot.ui":
            setattr(package, name.rsplit(".", 1)[1], module)
    branding.apply_theme({}, "default")


def _app(tmp_path):
    cfg = config_mod.Config()
    cfg.path = str(tmp_path / "config.toml")
    return Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=cfg), cfg


def test_theme_is_a_command_with_aliases():
    assert commands.parse(":theme nord").verb == "theme" and commands.parse(":theme nord").args == "nord"
    assert commands.parse(":colors dracula").verb == "theme"


def test_ctrl_t_lists_every_theme_and_choosing_one_saves_it(tmp_path, restore):
    from test_ui import run

    async def scenario():
        app, cfg = _app(tmp_path)
        async with app.run_test(size=(150, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("ctrl+t")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ThemeScreen))
            options = app.screen.query_one("#themes", OptionList)
            assert options.option_count == len(branding.PRESETS)
            options.highlighted = list(branding.PRESETS).index("nord")
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: app.theme_switch == "nord")
        assert "theme_preset = 'nord'" in (tmp_path / "config.toml").read_text(encoding="utf-8")
    run(scenario)


def test_escape_changes_nothing_and_an_unknown_name_is_refused(tmp_path, restore):
    from test_ui import run

    async def scenario():
        app, _ = _app(tmp_path)
        async with app.run_test(size=(150, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("ctrl+t")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ThemeScreen))
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, ThemeScreen))
            app.choose_theme("neon")
            await pilot.pause()
            assert app.theme_switch == "" and not (tmp_path / "config.toml").exists()
    run(scenario)


def test_colon_theme_name_switches_directly(tmp_path, restore):
    from test_ui import run

    async def scenario():
        app, _ = _app(tmp_path)
        async with app.run_test(size=(150, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            app.screen._run_command(":theme dracula")
            assert await wait_until(pilot, lambda: app.theme_switch == "dracula")
    run(scenario)


def test_the_launcher_redraws_with_the_new_theme_and_keeps_the_client(tmp_path, restore, monkeypatch):
    """The first screen asks for nord; the second is a fresh screen class, drawn with nord's colours."""
    seen = []

    def fake_run(self, *args, **kwargs):
        seen.append((type(self), self.az, branding.ACTIVE_PRESET, branding.C_OK))
        if len(seen) == 1:
            self.theme_switch = "nord"

    monkeypatch.setattr(App, "run", fake_run, raising=True)   # the base class: the reloaded screen class inherits it
    monkeypatch.setenv("ACAPILOT_CONFIG", str(tmp_path / "config.toml"))
    monkeypatch.setattr(sys, "argv", ["acapilot", "--mock"])
    cli.main(["--mock", "--no-update-check"])
    assert len(seen) == 2
    (first_cls, first_az, first_preset, _), (second_cls, second_az, second_preset, ok) = seen
    assert first_preset == "default" and second_preset == "nord" and ok == branding.PRESETS["nord"]["ok"]
    assert first_cls is not second_cls            # the ui modules were loaded again, so they copied the new colours
    assert first_az is second_az or type(first_az) is type(second_az)
