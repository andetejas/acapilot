"""The structure of an Azure answer (field names and value types), never its values.

`acapilot doctor --live` reads one real app, summarises each answer as a signature and compares it with what the
offline mock produces. A signature is safe to paste into a bug report: it has no values, and the names of free-form
keys (tags, identities, labels) are replaced by `{key}`.

    properties.template.containers[].image            -> ["str"]
    properties.template.initContainers                -> ["null"]       (Azure sent null)
"""
from __future__ import annotations

from dataclasses import dataclass

# Maps whose keys are data (tag names, identity resource ids, ...): the keys are not kept.
FREE_FORM = frozenset({"tags", "userassignedidentities", "labels", "annotations", "metadata", "claims"})
MAX_DEPTH = 12
MAX_KEY = 48


def _kind(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "dict"
    return type(value).__name__


def _key(name: str, parent: str) -> str:
    last = parent.rsplit(".", 1)[-1].rstrip("[]").lower()
    if last in FREE_FORM or len(name) > MAX_KEY or "/" in name:
        return "{key}"
    return name


def signature(document, _path: str = "", _out: dict | None = None, _depth: int = 0) -> dict[str, list[str]]:
    """{field path: sorted value types}. Items of a list share one path (`containers[]`)."""
    out = {} if _out is None else _out
    if _depth > MAX_DEPTH:
        return {path: sorted(kinds) for path, kinds in out.items()} if _out is None else out
    here = _path or "$"
    out.setdefault(here, set()).add(_kind(document))
    if isinstance(document, dict):
        for name, value in document.items():
            child = f"{_path}.{_key(str(name), _path)}" if _path else _key(str(name), "")
            signature(value, child, out, _depth + 1)
    elif isinstance(document, list):
        for value in document:
            signature(value, f"{_path}[]", out, _depth + 1)
    if _out is None:
        return {path: sorted(kinds) for path, kinds in out.items()}
    return out


def merge(*signatures: dict[str, list[str]]) -> dict[str, list[str]]:
    out: dict[str, set[str]] = {}
    for sig in signatures:
        for path, kinds in sig.items():
            out.setdefault(path, set()).update(kinds)
    return {path: sorted(kinds) for path, kinds in sorted(out.items())}


def nulls(sig: dict[str, list[str]]) -> list[str]:
    """Paths where Azure sent null."""
    return sorted(path for path, kinds in sig.items() if "null" in kinds and path != "$")


@dataclass(frozen=True)
class Gap:
    path: str
    real: tuple[str, ...]
    mock: tuple[str, ...]

    def __str__(self) -> str:
        if not self.mock:
            return f"{self.path}: Azure sends {'/'.join(self.real)}, the mock has no such field"
        return f"{self.path}: Azure sends {'/'.join(self.real)}, the mock only {'/'.join(self.mock)}"


def gaps(real: dict[str, list[str]], mock: dict[str, list[str]]) -> list[Gap]:
    """Where real Azure answers differ from the mock: a field the mock lacks, or a type the mock never sends."""
    out = []
    for path, kinds in sorted(real.items()):
        have = set(mock.get(path, ()))
        missing = set(kinds) - have
        # a list/dict that the mock fills is fine when Azure sends it empty; only report what the mock cannot produce
        if missing:
            out.append(Gap(path, tuple(sorted(kinds)), tuple(sorted(have))))
    return out
