"""Which app-list columns fit the terminal width (pure, no widgets)."""
from __future__ import annotations

ALL = ("status", "env", "name", "replicas", "image", "deployed", "deployer", "detail")
ALWAYS = ("status", "name", "replicas", "detail")
WIDE = 140
MEDIUM = 110


def visible_columns(width: int, env_selected: bool = False,
                    override: tuple[str, ...] | list[str] | None = None) -> tuple[str, ...]:
    """Column keys to show. Wide: all. 110-139: hide deployer and image. Below 110: also hide deployed and env.

    `env_selected` hides the environment column at any width (every row would repeat it). `override` (from the config)
    lists wanted keys; unknown keys are dropped and the always-visible ones are added back so the list never breaks.
    """
    if override:
        wanted = [key for key in ALL if key in set(override)]
        for key in ALWAYS:
            if key not in wanted:
                wanted.append(key)
        keys = [key for key in ALL if key in wanted]
    else:
        hidden: set[str] = set()
        if width < WIDE:
            hidden |= {"deployer", "image"}
        if width < MEDIUM:
            hidden |= {"deployed", "env"}
        keys = [key for key in ALL if key not in hidden]
    if env_selected:
        keys = [key for key in keys if key != "env"]
    return tuple(keys)


# Columns that grow into free room, in this order, up to a cap. NOTE (the last column) keeps what is left,
# at least NOTE_MIN.
GROW = (("image", 56), ("name", 48))
NOTE_MIN = 12
FRAME = 6   # NOTE's own padding, the frame border and the scroll bar


def grown_widths(total: int, wanted: tuple[str, ...], base: dict[str, int], content: dict[str, int]) -> dict[str, int]:
    """Column widths: the base widths, with TAG and then APP widened to fit their longest value when the terminal
    has room (never at the cost of NOTE's minimum). Each cell has 2 cells of padding."""
    widths = dict(base)
    free = total - FRAME - NOTE_MIN - sum(base[key] + 2 for key in wanted if key != "detail")
    for key, cap in GROW:
        if key not in wanted or free <= 0:
            continue
        extra = max(0, min(free, min(content.get(key, 0), cap) - base[key]))
        widths[key] += extra
        free -= extra
    return widths
