"""Screen snapshots (SVG) at the two sizes people use: 120x36 on a console font, 180x46 on a wide monitor.

They run on one CI job only (Linux, Python 3.13): other systems draw text slightly differently.
Refresh the baselines with `pytest -m snapshot --snapshot-update` and review the SVG diff in the pull request.
"""
import sys

import pytest
from test_ui import wait_until
from textual.widgets import DataTable

from acapilot import glyphs
from acapilot.config import Config
from acapilot.constants import PENDING
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot
from acapilot.ui.describe import DescribeScreen
from acapilot.ui.diagnose import DiagnoseScreen
from acapilot.ui.modals import HelpScreen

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


def _list_loaded(app):
    """Rows and statuses are final: statuses arrive after the rows, so row_count > 0 is not enough."""
    screen = app.screen
    table = screen.query_one("#apps", DataTable)
    targets = screen._status_targets()
    return (table.row_count == len(targets) > 0 and bool(screen._loaded_at) and not screen._busy_since
            and screen.pending == 0 and all(a.status != PENDING for a in targets)
            and all(str(table.get_row_at(i)[0]).split()[-1] != PENDING for i in range(table.row_count)))


async def _ready(pilot, app):
    assert await wait_until(pilot, lambda: _list_loaded(app)), "apps never fully loaded"


SCREEN_READY = {  # the screen is open and shows what it read
    "question_mark": lambda s: isinstance(s, HelpScreen),
    "w": lambda s: isinstance(s, DiagnoseScreen) and bool(s.checked)
    and (s.detectors is not None or bool(s.detector_error)),
    "d": lambda s: isinstance(s, DescribeScreen) and s.data is not None,
}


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
        assert await wait_until(pilot, lambda: SCREEN_READY["question_mark"](pilot.app.screen))
    assert snap_compare(make_app(mode), terminal_size=dims, run_before=run_before)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("key", ["w", "d"])
def test_why_and_describe(snap_compare, size, key):
    mode, dims = SIZES[size]

    async def run_before(pilot):
        await _ready(pilot, pilot.app)
        await pilot.press(key)
        assert await wait_until(pilot, lambda: SCREEN_READY[key](pilot.app.screen))
    assert snap_compare(make_app(mode), terminal_size=dims, run_before=run_before)
