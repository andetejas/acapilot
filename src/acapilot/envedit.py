"""Pure helpers for editing a container's environment variables (no Azure calls, no widgets).

Only plain `value` entries can be changed or added. Entries that use `secretRef` are never touched, shown or
copied: the secret itself stays in the app's secrets.
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass

from .masking import looks_secret

NAME = re.compile(r"^[-._a-zA-Z][-._a-zA-Z0-9]*$")
MAX_VALUE = 32768


class EnvEditError(ValueError):
    """The change cannot be made; the message is safe to show."""


@dataclass(frozen=True)
class Change:
    kind: str   # "add" | "edit" | "remove"
    name: str
    old: str | None
    new: str | None


def editable(entry: dict) -> bool:
    """A plain value entry (not a reference to a secret)."""
    return not entry.get("secretRef")


def validate_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise EnvEditError("Name is required.")
    if not NAME.match(name):
        raise EnvEditError("Name may use letters, digits, '-', '_' and '.', and must not start with a digit.")
    return name


def validate_value(value: str) -> str:
    value = "" if value is None else str(value)
    if len(value) > MAX_VALUE:
        raise EnvEditError(f"Value is longer than {MAX_VALUE} characters.")
    if "\x00" in value:
        raise EnvEditError("Value must not contain a NUL character.")
    return value


def find_container(containers: list[dict], name: str) -> dict:
    for container in containers:
        if container.get("name") == name:
            return container
    raise EnvEditError(f"Container '{name}' was not found in this app.")


def set_value(containers: list[dict], container: str, name: str, value: str, add: bool = False) -> list[dict]:
    """A copy of `containers` with the variable set. `add=True` creates it (it must not exist); otherwise it must
    exist and must not be a secret reference."""
    name, value = validate_name(name), validate_value(value)
    result = copy.deepcopy(containers)
    env = find_container(result, container).setdefault("env", [])
    existing = next((e for e in env if e.get("name") == name), None)
    if add:
        if existing is not None:
            raise EnvEditError(f"{name} already exists; edit it instead.")
        env.append({"name": name, "value": value})
        return result
    if existing is None:
        raise EnvEditError(f"{name} does not exist; add it instead.")
    if not editable(existing):
        raise EnvEditError(f"{name} comes from a secret and cannot be edited here.")
    existing["value"] = value
    return result


def diff(old_env: list[dict], new_env: list[dict]) -> list[Change]:
    """What differs between two env lists, by name (secret references compare by their reference)."""
    def table(env):
        return {e.get("name"): (f"secret:{e['secretRef']}" if e.get("secretRef") else e.get("value", ""))
                for e in env or []}
    before, after = table(old_env), table(new_env)
    changes = [Change("remove", n, before[n], None) for n in before if n not in after]
    changes += [Change("add", n, None, after[n]) for n in after if n not in before]
    changes += [Change("edit", n, before[n], after[n]) for n in after if n in before and before[n] != after[n]]
    return sorted(changes, key=lambda c: (c.name.lower(), c.kind))


def mask_for_display(name: str, value: str | None) -> str:
    """The value as the confirmation screen shows it: secret-looking values are hidden."""
    if value is None:
        return "(none)"
    return "***" if looks_secret(name, value) else value


def secret_looking(name: str, value: str) -> bool:
    """True when the new value looks like a secret and should live in the app's secrets instead."""
    return looks_secret(name, value)
