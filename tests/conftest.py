import pytest

from acapilot import glyphs


@pytest.fixture(autouse=True)
def unicode_glyphs():
    """Glyph mode is process-wide; start every test in unicode mode so results do not depend on test order."""
    glyphs.configure("unicode")
    yield
    glyphs.configure("unicode")
