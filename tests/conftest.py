import pytest

from acapilot import glyphs


@pytest.fixture(autouse=True)
def isolated_view_state(tmp_path, monkeypatch):
    """Never read or write the real ~/.acapilot/view-state.json from tests."""
    monkeypatch.setenv("ACAPILOT_VIEW_STATE", str(tmp_path / "view-state.json"))


@pytest.fixture(autouse=True)
def unicode_glyphs():
    """Glyph mode is process-wide; start every test in unicode mode so results do not depend on test order."""
    glyphs.configure("unicode")
    yield
    glyphs.configure("unicode")
