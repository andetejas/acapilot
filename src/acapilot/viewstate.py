"""Remember the app-list view between runs: ~/.acapilot/view-state.json (non-secret, atomic, 0600)."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

DEFAULT_PATH = Path.home() / ".acapilot" / "view-state.json"
SCHEMA = 1
# key -> expected type. Anything else in the file is ignored.
FIELDS = {"env": str, "status": str, "sort": str, "reverse": bool, "preview": bool, "wrap": bool, "app_id": str}


def _clean(data: object) -> dict:
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k in FIELDS and isinstance(v, FIELDS[k])}


def load(path: str | os.PathLike | None = None) -> dict:
    """The saved view, or {} when missing, unreadable, from another schema or malformed."""
    try:
        raw = json.loads(Path(path or DEFAULT_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict) or raw.get("schema") != SCHEMA:
        return {}
    return _clean(raw.get("view"))


def save(view: dict, path: str | os.PathLike | None = None) -> bool:
    """Write atomically with owner-only permissions. Never raises; returns whether it worked."""
    target = Path(path or DEFAULT_PATH)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".view-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"schema": SCHEMA, "view": _clean(view)}, handle)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return True
    except OSError:
        return False
