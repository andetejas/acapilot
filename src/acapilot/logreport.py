"""Markdown copy of what the log screen shows, for pasting into an incident chat (pure, masked by default)."""
from __future__ import annotations

from collections.abc import Sequence

from .masking import redact


def build_markdown(*, app: str, env: str, revision: str = "", replica: str = "", source: str = "",
                   window: str = "", counts: dict[str, int] | None = None, filters: Sequence[str] = (),
                   lines: Sequence[str], mask: bool = True) -> str:
    """Header (what, where, when, how many, which filters) plus a fenced block with the visible lines."""
    header = [f"**Logs: {app}** ({env})"]
    facts = [("Revision", revision), ("Replica", replica), ("Source", source), ("Window", window)]
    header.append(" | ".join(f"{label}: {value}" for label, value in facts if value))
    if counts:
        header.append("Lines: " + ", ".join(f"{name} {n}" for name, n in counts.items()))
    if filters:
        header.append("Filters: " + ", ".join(filters))
    header.append("Masked: " + ("yes (tokens, keys and passwords hidden)" if mask else "NO - review before sharing"))
    body = [redact(line) if mask else line for line in lines]
    text = "\n".join(body).replace("```", "'''")
    return "\n\n".join(part for part in ("\n".join(h for h in header if h), f"```text\n{text}\n```") if part) + "\n"
