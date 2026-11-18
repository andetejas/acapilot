"""Screen snapshots (SVG) at the two sizes people use: 120x36 on a console font, 180x46 on a wide monitor.

They run on one CI job only (Linux, Python 3.13): other systems draw text slightly differently.
Refresh the baselines with `pytest -m snapshot --snapshot-update` and review the SVG diff in the pull request.
"""
import sys

import pytest

from acapilot import glyphs
from acapilot.config import Config
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot

SNAPSHOT_PYTHON = (3, 13)
pytest.importorskip("pytest_textual_snapshot")
pytestmark = [
    pytest.mark.snapshot,
    pytest.mark.skipif(sys.platform != "linux" or sys.version_info[:2] != SNAPSHOT_PYTHON,
                       reason="snapshots are compared on Linux with Python 3.13 only"),
]

SIZES = {"safe-120x36": ("safe", (120, 36)), "unicode-180x46": ("unicode", (180, 46))}


@pytest.fixture(autouse=True)
def static_mode(monkeypatch):
    monkeypatch.setenv("ACAPILOT_STATIC", "1")
    # The header shows the version, which every release changes: pin it so a release never breaks the baselines.
    monkeypatch.setattr("acapilot.ui.apps.VERSION", "0.0.0")
    monkeypatch.setattr("acapilot.ui.app.__version__", "0.0.0")
    yield
    glyphs.configure("auto")


def make_app(mode):
    glyphs.configure(mode)
    return Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=Config(remember_view=False))


async def _ready(pilot, app):
    from test_ui import wait_until
    from textual.widgets import DataTable
    assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
    await pilot.pause(0.5)


@pytest.mark.parametrize("size", SIZES)
def test_apps_list(snap_compare, size):
    mode, dims = SIZES[size]

    async def run_before(pilot):
        await _ready(pilot, pilot.app)
    assert snap_compare(make_app(mode), terminal_size=dims, run_before=run_before)


@pytest.mark.parametrize("size", SIZES)
def test_help(snap_compare, size):
    mode, dims = SIZES[size]

    async def run_before(pilot):
        await _ready(pilot, pilot.app)
        await pilot.press("question_mark")
        await pilot.pause(0.3)
    assert snap_compare(make_app(mode), terminal_size=dims, run_before=run_before)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("key", ["w", "d"])
def test_why_and_describe(snap_compare, size, key):
    mode, dims = SIZES[size]

    async def run_before(pilot):
        await _ready(pilot, pilot.app)
        await pilot.press(key)
        await pilot.pause(1.5)
    assert snap_compare(make_app(mode), terminal_size=dims, run_before=run_before)
