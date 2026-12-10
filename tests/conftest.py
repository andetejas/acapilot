import pytest

from acapilot import ca_bundle, glyphs, viewstate


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Never read or write the real ~/.acapilot (config, view state, apps cache, crash reports, CA bundle).

    HOME/USERPROFILE cover everything resolved with expanduser at call time; the module-level DEFAULT_PATHs were
    computed at import, before this fixture, so they are redirected too. Variables from the developer's shell that
    would change behaviour (a personal config, a CA bundle) are removed."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("ACAPILOT_CRASH_DIR", str(home / ".acapilot" / "crash"))
    monkeypatch.setenv("ACAPILOT_NO_WATCHDOG", "1")   # tests that exercise the watchdog turn it on themselves
    for name in ("ACAPILOT_CONFIG", "ACAPILOT_CA_BUNDLE", "REQUESTS_CA_BUNDLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(viewstate, "DEFAULT_PATH", home / ".acapilot" / "view-state.json")
    monkeypatch.setattr(ca_bundle, "DEFAULT_PATH", home / ".acapilot" / "ca-bundle.pem")
    return home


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
