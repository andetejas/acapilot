"""'updated 12s ago' text and an ASCII spinner (braille frames are missing from Windows console fonts)."""
from __future__ import annotations

SPINNER = "-\\|/"


def ago(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 5:
        return "just now"
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def spinner(tick: int) -> str:
    return SPINNER[int(tick) % len(SPINNER)]
