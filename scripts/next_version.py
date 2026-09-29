#!/usr/bin/env python3
"""Work out the version a merge to main releases. Used by .github/workflows/version-on-main.yml.

Rules (semantic versioning, starting at 0.1.0):
- If the version in src/acapilot/__init__.py has no release tag yet, release it as it is. That is how the first
  0.1.0 is released, and how a version set by hand is released.
- Otherwise bump the patch number: 0.1.0 -> 0.1.1 -> 0.1.2.
- "[minor]" in the pull request title bumps the minor number: 0.1.7 -> 0.2.0.
- "[major]" in the pull request title bumps the major number: 0.4.2 -> 1.0.0.

Only the title counts, never the rest of the message: a squash merge puts every commit message of the pull request
in the body, and a commit that merely mentions "[major]" must not release a major version (that is how 1.0.0 was
released by mistake).

    python scripts/next_version.py --current 0.1.3 --message "Add jobs screen [minor]" --tag-exists
    -> 0.2.0
"""
from __future__ import annotations

import argparse
import re
import sys

VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def pull_request_title(message: str) -> str:
    """The title from a merge commit message.

    Squash merge: the first line ("Add jobs screen (#12)"). Merge commit: the first line is
    "Merge pull request #12 from owner/branch" and the title is the next non-empty line.
    """
    lines = [line.strip() for line in (message or "").splitlines() if line.strip()]
    if not lines:
        return ""
    if re.match(r"^Merge pull request #\d+ ", lines[0]) and len(lines) > 1:
        return lines[1]
    return lines[0]


def next_version(current: str, message: str = "", tag_exists: bool = True) -> str:
    match = VERSION.match(current.strip())
    if not match:
        raise ValueError(f"not a MAJOR.MINOR.PATCH version: {current!r}")
    if not tag_exists:
        return current.strip()
    major, minor, patch = (int(x) for x in match.groups())
    text = pull_request_title(message).lower()
    if "[major]" in text:
        return f"{major + 1}.0.0"
    if "[minor]" in text:
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--current", required=True)
    parser.add_argument("--message", default="")
    parser.add_argument("--tag-exists", action="store_true", help="the current version is already released")
    args = parser.parse_args(argv)
    print(next_version(args.current, args.message, args.tag_exists))
    return 0


if __name__ == "__main__":
    sys.exit(main())
