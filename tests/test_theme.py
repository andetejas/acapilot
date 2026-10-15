"""Every colour comes from branding, so [theme] in config.toml can change any of them."""
import pathlib
import re

from acapilot import branding, constants, logs

SRC = pathlib.Path(__file__).resolve().parent.parent / "src" / "acapilot"


def test_no_colour_is_hard_coded_outside_branding():
    offenders = []
    for path in SRC.rglob("*.py"):
        if path.name in ("branding.py", "config.py"):   # config.py only shows colours in sample text
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"#[0-9a-fA-F]{6}\b", line):
                offenders.append(f"{path.relative_to(SRC)}:{number}")
    assert not offenders, "use a branding.C_* colour instead: " + ", ".join(offenders)


def test_default_colours_are_unchanged():
    assert constants.STYLE["UP"] == "bold #7ee787" and constants.STYLE["FAILED"] == "bold #ff6b6b"
    assert constants.STYLE["UNHEALTHY"] == "bold #ffd866" and constants.STYLE["UNKNOWN"] == "#8b949e"
    assert logs.SOURCE_STYLE["system"] == "bold white on #8b5cf6"


def test_theme_changes_status_and_log_colours(monkeypatch):
    for name in branding.THEME_KEYS.values():
        monkeypatch.setattr(branding, name, getattr(branding, name))   # restored after the test
    style = constants.STYLE
    branding.apply_theme({"ok": "#00ff00", "warn": "#123456", "system": "#abcdef", "unknown-key": "#000001"})
    try:
        assert style["UP"] == "bold #00ff00" and style["UNHEALTHY"] == "bold #123456"   # same dict, updated
        assert logs.SOURCE_STYLE["system"] == "bold white on #abcdef"
    finally:
        monkeypatch.undo()
        constants.rebuild_styles()
        logs.rebuild_styles()
    assert constants.STYLE["UP"] == "bold #7ee787"


def test_every_theme_key_is_a_colour_in_branding():
    for key, name in branding.THEME_KEYS.items():
        assert re.fullmatch(r"#[0-9a-f]{6}", getattr(branding, name)), key
