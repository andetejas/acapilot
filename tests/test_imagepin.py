"""Images that use :latest or no tag are flagged in the list, describe and diagnosis, and :unpinned filters them."""
from __future__ import annotations

import pytest
from test_diagnose import app_info, rev
from test_ui import make_app, run, wait_until
from textual.widgets import DataTable

from acapilot.diagnose import INFO, OK, analyze
from acapilot.imagepin import LATEST, UNTAGGED, pin_issue, unpinned
from acapilot.ui.commands import parse


@pytest.mark.parametrize("image, issue", [
    ("registry.example.invalid/team/api:latest", LATEST),
    ("registry.example.invalid/team/api:LATEST", LATEST),
    ("registry.example.invalid/team/api", UNTAGGED),
    ("registry.example.invalid:5000/team/api", UNTAGGED),      # the port is not a tag
    ("nginx", UNTAGGED),
    ("registry.example.invalid:5000/team/api:1.4.2", ""),
    ("registry.example.invalid/team/api:latest@sha256:" + "a" * 64, ""),   # a digest pins it
    ("registry.example.invalid/team/api@sha256:" + "b" * 64, ""),
    ("", ""), (None, ""), ("-", ""),
])
def test_pin_issue(image, issue):
    assert pin_issue(image) == issue


def test_unpinned_keeps_order_and_drops_duplicates():
    images = ["a:latest", "b:1.0", "c", "a:latest", None]
    assert unpinned(images) == [("a:latest", LATEST), ("c", UNTAGGED)]


def _revision(image):
    r = rev("app--v2")
    r["properties"]["template"]["containers"][0]["image"] = image
    return r


def test_diagnosis_flags_an_unpinned_image_without_hiding_ok():
    revision = _revision("registry.example.invalid/team/app:latest")
    findings = analyze(app_info(), {"properties": {"template": revision["properties"]["template"]}}, [revision], {})
    pin = [f for f in findings if f.category == "image-pin"]
    assert len(pin) == 1 and pin[0].severity == INFO
    assert ":latest" in pin[0].evidence[0] and "tag" in pin[0].hints[0]
    assert any(f.severity == OK for f in findings)   # informational only: the app is still healthy


def test_diagnosis_is_quiet_for_a_versioned_image():
    revision = _revision("registry.example.invalid/team/app:1.4.2")
    findings = analyze(app_info(), {"properties": {"template": revision["properties"]["template"]}}, [revision], {})
    assert not any(f.category == "image-pin" for f in findings)


def test_unpinned_command_is_a_verb():
    assert parse(":unpinned").verb == "unpinned"
    assert parse(":latest").verb == "unpinned"


def test_list_marks_and_filters_unpinned_images():
    async def scenario():
        app = make_app()
        row = app.az.rows[0]
        row["image"] = "registry.example.invalid/demo/" + row["name"] + ":latest"
        async with app.run_test(size=(180, 46)) as pilot:
            screen = app.screen
            table = screen.query_one("#apps", DataTable)
            assert await wait_until(pilot, lambda: table.row_count > 1 and any(
                a.name == row["name"] and a.image.endswith(":latest") for a in screen.all_apps))
            screen.env_choice = ""
            screen._run_command(":unpinned")
            assert await wait_until(pilot, lambda: 0 < table.row_count < len(screen.all_apps))
            names = {a.name for a in screen._visible()}
            assert names == {row["name"]}
            cell = table.get_row_at(0)[screen._columns.index("image")]
            assert str(cell).endswith("!")
            screen._run_command(":all")
            assert await wait_until(pilot, lambda: table.row_count == len(screen.all_apps))
            assert not screen.unpinned_only
    run(scenario)
