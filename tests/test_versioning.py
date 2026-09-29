"""Release numbering: 0.1.0, then 0.1.1, 0.1.2 ... with [minor] / [major] markers (scripts/next_version.py)."""
import importlib.util
import pathlib
import re

import pytest

import acapilot

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("next_version", ROOT / "scripts" / "next_version.py")
next_version_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(next_version_mod)
next_version = next_version_mod.next_version


def test_patch_bump_by_default():
    assert next_version("0.1.0", "Add log badges") == "0.1.1"
    assert next_version("0.1.9", "Fix filter") == "0.1.10"


def test_markers_bump_minor_and_major():
    assert next_version("0.1.7", "Add jobs screen [minor]") == "0.2.0"
    assert next_version("0.4.2", "Stable release [MAJOR]") == "1.0.0"


def test_an_untagged_version_is_released_as_it_is():
    assert next_version("0.1.0", "anything", tag_exists=False) == "0.1.0"


def test_rejects_bad_versions():
    with pytest.raises(ValueError):
        next_version("0.1", "")


def test_package_version_follows_the_new_line():
    assert re.fullmatch(r"\d+\.\d+\.\d+", acapilot.__version__)
    assert acapilot.__version__.startswith("0.") and int(acapilot.__version__.split(".")[1]) < 5, \
        "versions restarted at 0.1.0; 0.5-0.9 are the retired builds"


def test_only_the_pull_request_title_can_bump_minor_or_major():
    # The squash message of PR #32: a commit description inside it mentioned "[minor]/[major]" and released 1.0.0.
    squash = ("Andetejas optimize performance (#32)\n\n* Restart versioning at 0.1.0\n\n"
              "- Version 0.1.0; [minor]/[major] in the PR title bump further.\n")
    assert next_version("0.1.0", squash) == "0.1.1"
    assert next_version("0.1.0", "Add jobs screen [minor] (#40)\n\n* wip") == "0.2.0"
    merge = "Merge pull request #41 from andetejas/branch\n\nNew diagnosis engine [minor]\n\nmentions [major]"
    assert next_version("0.1.0", merge) == "0.2.0"


def test_package_version_is_not_the_withdrawn_release():
    assert acapilot.__version__ != "1.0.0"
