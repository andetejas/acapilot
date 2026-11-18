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
