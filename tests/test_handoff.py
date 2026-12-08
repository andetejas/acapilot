"""Hand-off: the evidence bundle and the postmortem draft are read-only, masked and honest about their limits."""
import io
from contextlib import redirect_stderr, redirect_stdout

from test_ui import make_app, run, wait_until
from textual.widgets import DataTable

from acapilot import cli, handoff
from acapilot.mock import MockAzure
from acapilot.models import AppInfo


def _snapshot(scenario="revfail", mock=None):
    az = mock or MockAzure()
    row = next(r for r in az.rows if az.scenario.get(r["id"]) == scenario)
    return az, handoff.collect(az, AppInfo.from_graph(row))


def test_the_bundle_has_every_section_and_names_the_top_suspect():
    _, snap = _snapshot()
    text = handoff.bundle_text(snap)
    for heading in ("# Evidence:", "## State now", "## Revisions", "## What changed", "## Recent changes",
                    "## Findings", "## Limits of this snapshot"):
        assert heading in text
    assert "1. **image**" in text and "not a verdict" in text


def test_the_postmortem_is_a_draft_with_blanks_for_a_person():
    _, snap = _snapshot()
    text = handoff.postmortem_text(snap)
    assert text.startswith("# Postmortem (draft):") and text.count("TODO") >= 6
    assert "Candidate causes (not confirmed)" in text and "## Timeline" in text


def test_a_read_that_fails_becomes_a_gap_not_an_error():
    class Broken(MockAzure):
        def activity(self, *args, **kwargs):
            raise RuntimeError("403 Forbidden for token=abc123secretvalue")

    _, snap = _snapshot(mock=Broken())
    assert any(gap.startswith("activity log") for gap in snap.gaps)
    text = handoff.bundle_text(snap)
    assert "Could not read activity log" in text and "abc123secretvalue" not in text


def test_log_lines_are_masked():
    az = MockAzure()
    row = next(r for r in az.rows if az.scenario.get(r["id"]) == "revfail")
    line = "connect failed password=hunter2hunter2 Authorization: Bearer abcdefghijklmnop12345"
    az.recent_logs = lambda *a, **k: [line]
    snap = handoff.collect(az, AppInfo.from_graph(row))
    text = handoff.bundle_text(snap)
    assert "hunter2hunter2" not in text and "abcdefghijklmnop12345" not in text


def test_a_one_revision_app_still_gives_a_report():
    az = MockAzure()
    row = az.rows[0]
    az.revs[row["id"]] = az.revs[row["id"]][:1]
    snap = handoff.collect(az, AppInfo.from_graph(row))
    assert "nothing to compare" in handoff.bundle_text(snap)
    assert handoff.postmortem_text(snap).startswith("# Postmortem (draft)")


def _run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli._report(list(argv))
    return code, out.getvalue(), err.getvalue()


def test_acapilot_report_prints_a_draft_and_never_overwrites(tmp_path):
    code, out, _ = _run_cli("identity-api", "--mock", "-e", "dev")
    assert code == 0 and out.startswith("# Postmortem (draft): identity-api")
    target = tmp_path / "pm.md"
    assert _run_cli("identity-api", "--mock", "-e", "dev", "--evidence", "--out", str(target))[0] == 0
    assert target.read_text(encoding="utf-8").startswith("# Evidence: identity-api")
    code, _, err = _run_cli("identity-api", "--mock", "-e", "dev", "--out", str(target))
    assert code == 1 and "already exists" in err
    assert target.read_text(encoding="utf-8").startswith("# Evidence:")


def test_acapilot_report_explains_a_missing_or_ambiguous_name():
    code, _, err = _run_cli("no-such-app", "--mock")
    assert code == 1 and "No app named" in err
    code, _, err = _run_cli("identity-api", "--mock")
    assert code == 1 and "use -e or -s" in err


def test_b_copies_the_bundle_from_the_apps_list():
    async def scenario():
        app = make_app()
        copied = []
        app.copy_text = lambda text, what="text": copied.append(text)
        async with app.run_test(size=(180, 46)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            app_id = next(i for i, s in app.az.scenario.items() if s == "revfail")
            table = app.screen.query_one("#apps", DataTable)
            table.move_cursor(row=table.get_row_index(app_id))
            await pilot.press("B")
            assert await wait_until(pilot, lambda: bool(copied))
            assert copied[0].startswith("# Evidence:")
    run(scenario)
