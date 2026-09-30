"""Crash safety net: an unexpected error writes a crash log and a short, friendly message instead of a wall of
Python traceback.

The log has the traceback without local variables (Textual's default traceback shows them, and they can hold
access tokens), and anything that still looks like a secret is masked before it is written.
"""
from __future__ import annotations

import os
import platform
import re
import sys
import traceback
from datetime import datetime
from pathlib import Path

KEEP = 10  # crash logs kept; older ones are removed

_SECRETS = [
    (re.compile(r"(Bearer\s+)[\w\-.~+/]+=*", re.I), r"\1***"),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"), "***jwt***"),
    (re.compile(r"((?:AccountKey|SharedAccessKey|Password|Pwd|sig|client_secret|token|api[-_]?key)\s*[=:]\s*)"
                r"['\"]?[^\s;'\"&,]+", re.I), r"\1***"),
    (re.compile(r"(\"(?:token|accessToken|access_token|password|secret|value)\"\s*:\s*\")[^\"]*", re.I), r"\1***"),
]


def redact(text: str) -> str:
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


def crash_dir() -> Path:
    base = os.environ.get("ACAPILOT_CRASH_DIR") or os.path.join(os.path.expanduser("~"), ".acapilot", "crash")
    return Path(base)


def write_crash_log(error: BaseException, context: dict | None = None, folder: Path | None = None) -> Path | None:
    """Write the crash log and return its path (None when even that is impossible)."""
    from . import __version__
    folder = folder or crash_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"crash-{datetime.now():%Y%m%d-%H%M%S}.log"
        lines = [
            f"acapilot {__version__} crash report",
            f"time: {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}",
            f"python: {sys.version.split()[0]} ({'exe' if getattr(sys, 'frozen', False) else 'source'})",
            f"os: {platform.platform()}",
        ]
        lines += [f"{key}: {value}" for key, value in (context or {}).items()]
        lines += ["", "".join(traceback.format_exception(type(error), error, error.__traceback__))]
        path.write_text(redact("\n".join(lines)), encoding="utf-8")
        _prune(folder)
        return path
    except OSError:
        return None


def _prune(folder: Path) -> None:
    logs = sorted(folder.glob("crash-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in logs[KEEP:]:
        try:
            old.unlink()
        except OSError:
            pass


def friendly_message(error: BaseException, path: Path | None) -> str:
    where = f"The details are saved in:\n  {path}\n" if path else "The details could not be saved.\n"
    return (f"\nacapilot stopped because of an unexpected error: {type(error).__name__}: {redact(str(error))[:300]}\n"
            f"{where}"
            "Your Azure login and settings are not affected; start acapilot again to continue.\n"
            "Please attach the crash file to an issue: https://github.com/andetejas/acapilot/issues\n")


def install_excepthook() -> None:
    """For errors outside the UI (start-up, config): same crash log and message instead of a traceback."""
    previous = sys.excepthook

    def hook(kind, error, tb):
        if issubclass(kind, (KeyboardInterrupt, SystemExit)):
            return previous(kind, error, tb)
        error.__traceback__ = tb
        sys.stderr.write(friendly_message(error, write_crash_log(error, {"where": "start-up"})))
    sys.excepthook = hook
