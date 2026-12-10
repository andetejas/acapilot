"""Optional debug log: every Azure call, with status, timing and request id.

Off by default. Enable with --debug (writes to ~/.acapilot/debug.log) or --debug PATH.
Support tickets to Azure usually need the x-ms-request-id, which is logged here.
"""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler

logger = logging.getLogger("acapilot")
logger.addHandler(logging.NullHandler())
_enabled = False


def default_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".acapilot", "debug.log")


def enable(path: str | None = None) -> str:
    """Start writing a debug log; returns the file it writes to."""
    global _enabled
    path = path or default_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    _enabled = True
    logger.info("debug log started: %s", path)
    return path


def is_enabled() -> bool:
    return _enabled


def log_call(method: str, url: str, status: int | str, seconds: float, request_id: str = "") -> None:
    from . import stall
    stall.note_call(method, url, status, seconds)   # always kept in memory for a stall report (names scrubbed)
    if _enabled:
        logger.debug("%s %s -> %s in %.2fs%s", method, url.split("?")[0], status, seconds,
                     f" request-id={request_id}" if request_id else "")
