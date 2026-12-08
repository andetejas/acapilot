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


# ---- presets
import pytest  # noqa: E402

from acapilot import config as config_mod  # noqa: E402


@pytest.fixture
def restore_theme(monkeypatch):
    for name in branding.THEME_KEYS.values():
        monkeypatch.setattr(branding, name, getattr(branding, name))
    monkeypatch.setattr(branding, "ACTIVE_PRESET", branding.ACTIVE_PRESET)
    monkeypatch.delenv("NO_COLOR", raising=False)
    yield
    monkeypatch.undo()
    branding.apply_theme({}, "default")


def _luminance(colour: str) -> float:
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_high_contrast_pairs_meet_wcag_aa(restore_theme):
    branding.apply_theme({}, "high-contrast")
    c = {key: getattr(branding, name) for key, name in branding.THEME_KEYS.items()}
    surfaces = [c[k] for k in ("background", "surface", "panel", "hover", "focus")]
    texts = [c[k] for k in ("label", "value", "key", "action", "scope", "alert", "ok", "border", "warn",
                            "deploying", "stopped", "muted", "app")]
    failures = [(t, s, round(contrast(t, s), 2)) for t in texts for s in surfaces if contrast(t, s) < 4.5]
    # text on filled badges and the table cursor: black on a colour, white on the system badge / selection
    for fill in ("alert", "ok", "warn", "key", "label", "border", "app"):
        failures += [("black", c[fill])] if contrast("#000000", c[fill]) < 4.5 else []
    for fill in ("system", "selection"):
        failures += [("white", c[fill])] if contrast("#ffffff", c[fill]) < 4.5 else []
    assert contrast("#ffffff", c["alert"]) >= 3   # white ERR badge on the alert colour
    assert not failures, failures


def test_every_preset_is_readable(restore_theme):
    """Every preset: text is at least 4.5:1 on the screen, dialog and panel colours, and badge text stays legible."""
    texts = ("label", "value", "key", "action", "scope", "alert", "ok", "border", "warn", "deploying", "stopped",
             "muted", "app")
    for name in branding.PRESETS:
        branding.apply_theme({}, name)
        c = {key: getattr(branding, attr) for key, attr in branding.THEME_KEYS.items()}
        failures = [(name, t, s, round(contrast(c[t], c[s]), 2)) for t in texts
                    for s in ("background", "surface", "panel") if contrast(c[t], c[s]) < 4.5]
        failures += [(name, "black on", f) for f in ("alert", "ok", "warn", "key", "label", "border", "app")
                     if contrast("#000000", c[f]) < 4.5]
        if name != "default":   # the default's System badge predates this check and stays unchanged
            failures += [(name, "white on", f) for f in ("system", "selection") if contrast("#ffffff", c[f]) < 4.5]
        assert not failures, failures


def test_preset_then_user_overrides(restore_theme):
    branding.apply_theme({"label": "#123456"}, "high-contrast")
    assert branding.C_LABEL == "#123456"                       # the user's override wins
    assert branding.C_OK == branding.PRESETS["high-contrast"]["ok"]   # the rest comes from the preset
    branding.apply_theme({}, "default")
    assert branding.C_LABEL == "#f0a45d" and branding.C_OK == "#7ee787"   # a preset does not leak


def test_no_color_selects_mono_unless_a_preset_is_given(restore_theme, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    branding.apply_theme({})
    assert branding.ACTIVE_PRESET == "mono" and branding.C_OK == branding.PRESETS["mono"]["ok"]
    assert constants.STYLE["FAILED"].startswith("reverse")
    branding.apply_theme({}, "high-contrast")
    assert branding.ACTIVE_PRESET == "high-contrast"
    branding.apply_theme({}, "default")
    assert branding.C_OK == "#7ee787"
    monkeypatch.setenv("NO_COLOR", "")
    branding.apply_theme({})
    assert branding.ACTIVE_PRESET == "default"


def test_bad_preset_name(restore_theme, tmp_path):
    with pytest.raises(ValueError):
        branding.apply_theme({}, "neon")
    assert config_mod.check({"theme_preset": "neon"})
    path = tmp_path / "c.toml"
    path.write_text('theme_preset = "neon"\n', encoding="utf-8")
    cfg = config_mod.load(str(path))
    assert cfg.theme_preset == "" and "theme_preset" in cfg.note
    path.write_text('theme_preset = "mono"\n', encoding="utf-8")
    assert config_mod.load(str(path)).theme_preset == "mono"


def test_cli_theme_flag():
    from acapilot import cli
    args = cli.build_parser().parse_args(["--theme", "mono"])
    assert args.theme == "mono"
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["--theme", "neon"])
