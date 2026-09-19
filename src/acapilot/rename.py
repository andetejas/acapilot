#!/usr/bin/env python3
"""Rebrand the whole project in one command.

    python tools/rename.py acatop

Renames the package directory, the console command, the class name and every
mention in code, tests, docs and CI. The ASCII logo in src/<name>/branding.py is
the one thing you may want to regenerate afterwards:

    pip install pyfiglet && python -c "import pyfiglet; print(pyfiglet.figlet_format('acatop', font='chunky'))"
"""
from __future__ import annotations

import pathlib
import re
import sys

OLD = "acapilot"
SKIP_DIRS = {".git", ".venv", "dist", "build", "__pycache__", ".pytest_cache", ".ruff_cache"}
TEXT_SUFFIXES = {".py", ".toml", ".md", ".yml", ".yaml", ".cfg", ".txt", ".ini", ""}


def variants(old: str, new: str) -> list[tuple[str, str]]:
    return [(old, new), (old.capitalize(), new.capitalize()), (old.upper(), new.upper())]


def main() -> None:
    if len(sys.argv) != 2 or not re.fullmatch(r"[a-z][a-z0-9_-]{1,29}", sys.argv[1]):
        sys.exit("Usage: python tools/rename.py <newname>   (lowercase letters, digits, - or _)")
    new = sys.argv[1]
    root = pathlib.Path(__file__).resolve().parent.parent
    pairs = variants(OLD, new)
    changed = 0
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts) or not path.is_file():
            continue
        if path.suffix not in TEXT_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        updated = text
        for old_form, new_form in pairs:
            updated = updated.replace(old_form, new_form)
        if updated != text:
            path.write_text(updated, encoding="utf-8")
            changed += 1
    package = root / "src" / OLD
    if package.is_dir():
        package.rename(root / "src" / new)
    print(f"Renamed {OLD} -> {new} in {changed} files.")
    print(f"Next: pip install -e '.[dev]' && pytest && {new} --mock")
    print(f"Optional: regenerate the ASCII logo in src/{new}/branding.py")


if __name__ == "__main__":
    main()
