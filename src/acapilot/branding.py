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


def apply_theme(overrides: dict[str, str]) -> None:
    """Let a config file override any colour (e.g. theme.label = \"#ff0000\")."""
    mapping = {"label": "C_LABEL", "value": "C_VALUE", "key": "C_KEY", "action": "C_ACTION",
               "scope": "C_SCOPE", "alert": "C_ALERT", "ok": "C_OK", "border": "C_BORDER"}
    for key, value in (overrides or {}).items():
        if name := mapping.get(key.lower()):
            globals()[name] = value
