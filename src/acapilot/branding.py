"""Everything name- and colour-related lives here, so renaming the tool is a one-file change."""
from __future__ import annotations

C_LABEL = "#f0a45d"      # info labels, logo, current crumb


C_VALUE = "#ffffff"


C_KEY = "#4fb4ff"        # key hints


C_ACTION = "#b9c0c7"


C_SCOPE = "#ff79c6"      # the (scope) part of a frame title


C_ALERT = "#ff6b6b"


C_OK = "#7ee787"


C_BORDER = "#2f81f7"

# Status and surface colours. Every colour on screen comes from this file, so [theme] in config.toml can change
# any of them (see THEME_KEYS).
C_WARN = "#ffd866"       # UNHEALTHY, warning badges
C_DEPLOYING = "#b392f0"
C_STOPPED = "#ff9e64"
C_MUTED = "#8b949e"      # UNKNOWN
C_APP = "#4fd1c5"        # App badge in logs
C_SYSTEM = "#8b5cf6"     # System badge in logs
C_BG = "#000000"         # screen background
C_SURFACE = "#0d1117"    # dialogs
C_PANEL = "#161b22"      # search box, filter pills
C_HOVER = "#16181d"      # table row under the mouse
C_FOCUS = "#1f2937"      # focused search box
C_SELECTION = "#264f78"  # mouse text selection


LOGO_INNER = 30  # cells between the two vertical borders


def logo_box(lines: list[str]) -> str:
    """Frame text lines in the logo box. Every row is padded to the same width, so borders always line up."""
    from rich.cells import cell_len
    rows = ["  ╭" + "─" * LOGO_INNER + "╮"]
    for line in lines:
        pad = max(LOGO_INNER - cell_len(line), 0)
        rows.append("  │" + " " * (pad // 2) + line + " " * (pad - pad // 2) + "│")
    rows.append("  ╰" + "─" * LOGO_INNER + "╯")
    return "\n".join(rows)


LOGO_MARK = "☁"
LOGO_WORDMARK = "A C A P I L O T"
LOGO_TITLE = f"{LOGO_MARK}  {LOGO_WORDMARK}"
LOGO_SUBTITLE = "Azure Container Apps · by Ande"
LOGO = logo_box([LOGO_TITLE, LOGO_SUBTITLE])  # 4 lines, the height of the compact header


APP_NAME = "acapilot"
TAGLINE = "a k9s-style terminal UI for Azure Container Apps"


THEME_KEYS = {"label": "C_LABEL", "value": "C_VALUE", "key": "C_KEY", "action": "C_ACTION",
              "scope": "C_SCOPE", "alert": "C_ALERT", "ok": "C_OK", "border": "C_BORDER", "warn": "C_WARN",
              "deploying": "C_DEPLOYING", "stopped": "C_STOPPED", "muted": "C_MUTED", "app": "C_APP",
              "system": "C_SYSTEM", "background": "C_BG", "surface": "C_SURFACE", "panel": "C_PANEL",
              "hover": "C_HOVER", "focus": "C_FOCUS", "selection": "C_SELECTION"}


DEFAULT_COLOURS = {name: globals()[name] for name in THEME_KEYS.values()}
ACTIVE_PRESET = "default"

# Whole-theme presets. Each only lists what differs from the default; [theme] overrides are applied on top.
PRESETS: dict[str, dict[str, str]] = {
    "default": {},
    # Bright colours on black; every text/background pair is at least 4.5:1 (tests/test_theme.py checks this).
    "high-contrast": {
        "label": "#ffb000", "value": "#ffffff", "key": "#5cc8ff", "action": "#ffffff", "scope": "#ff90ff",
        "alert": "#ff4d4d", "ok": "#4dff4d", "border": "#5cc8ff", "warn": "#ffff4d", "deploying": "#d0b0ff",
        "stopped": "#ffa060", "muted": "#c8c8c8", "app": "#40ffe0", "system": "#6a2cd8",
        "background": "#000000", "surface": "#000000", "panel": "#1c1c1c", "hover": "#222222",
        "focus": "#202020", "selection": "#0000b0"},
    # White and grey only (also chosen by NO_COLOR). Status keeps its symbol; emphasis is bold or reverse.
    "mono": {
        "label": "#ffffff", "value": "#ffffff", "key": "#ffffff", "action": "#d0d0d0", "scope": "#ffffff",
        "alert": "#ffffff", "ok": "#ffffff", "border": "#d0d0d0", "warn": "#ffffff", "deploying": "#d0d0d0",
        "stopped": "#d0d0d0", "muted": "#9a9a9a", "app": "#ffffff", "system": "#5a5a5a",
        "background": "#000000", "surface": "#000000", "panel": "#262626", "hover": "#1c1c1c",
        "focus": "#303030", "selection": "#4a4a4a"},
}


def resolve_preset(preset: str | None = None) -> str:
    """The preset to use: an explicit name wins; otherwise mono when NO_COLOR is set (non-empty); else default."""
    if preset:
        if preset not in PRESETS:
            raise ValueError(f"unknown theme preset {preset!r}; choose one of {', '.join(PRESETS)}")
        return preset
    import os
    return "mono" if os.environ.get("NO_COLOR") else "default"


def apply_theme(overrides: dict[str, str] | None = None, preset: str | None = None) -> None:
    """Apply a preset, then let a config file override any colour (e.g. theme.label = \"#ff0000\").

    Must run before the UI modules are imported (cli.py does this): they copy the colours when they load.
    Tables built from colours (status styles, log badges) are rebuilt here in case they were already imported.
    """
    global ACTIVE_PRESET
    name = resolve_preset(preset)
    ACTIVE_PRESET = name
    values = {THEME_KEYS[k]: v for k, v in PRESETS[name].items()}
    for key, value in (overrides or {}).items():
        if attr := THEME_KEYS.get(key.lower()):
            values[attr] = value
    for attr, default in DEFAULT_COLOURS.items():
        globals()[attr] = values.get(attr, default)
    import sys
    for module_name in ("acapilot.constants", "acapilot.logs"):
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, "rebuild_styles"):
            module.rebuild_styles()
