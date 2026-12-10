"""Stall report: a hung screen leaves a file saying where acapilot was stuck, with no app names or log lines."""
import time

from test_ui import make_app, run, wait_until
from textual.widgets import DataTable

from acapilot import stall


def blocked_here(seconds):
    time.sleep(seconds)


def test_scrub_url_removes_names_and_ids():
    url = ("https://management.azure.com/subscriptions/0f2a4b6c-1111-4222-8333-444455556666/resourceGroups/rg-secret/"
           "providers/Microsoft.App/containerApps/billing-api/revisions/billing-api--v5?api-version=2024")
    text = stall.scrub_url(url)
    assert "billing-api" not in text and "rg-secret" not in text and "0f2a4b6c" not in text
    assert "containerApps/<n>" in text and "api-version" not in text


def test_a_blocked_ui_thread_is_written_with_its_stack_and_then_recovered(tmp_path):
    seen = []
    dog = stall.Watchdog(tmp_path, limit=0.4, poll=0.05, context=lambda: {"screen": "AppsScreen"},
                         on_report=lambda path, seconds: seen.append((path, seconds)))
    stall.note_call("GET", "https://management.azure.com/subscriptions/abc/resourceGroups/secret-rg/x", 200, 0.3)
    dog.start()
    dog.beat()
    blocked_here(1.2)            # the UI thread does not beat for longer than the limit
    dog.beat()
    deadline = time.time() + 3
    while not seen and time.time() < deadline:
        time.sleep(0.05)
    dog.stop()
    files = list(tmp_path.glob("stall-*.log"))
    assert len(files) == 1 and seen and seen[0][0] == files[0]
    text = files[0].read_text(encoding="utf-8")
    assert "blocked_here" in text and "UI thread (the screen)" in text       # where it was stuck
    assert "screen: AppsScreen" in text and "secret-rg" not in text           # facts yes, names no
    assert "recovered: the screen answered again" in text


def test_no_report_when_the_heartbeat_keeps_coming(tmp_path):
    dog = stall.Watchdog(tmp_path, limit=0.4, poll=0.05)
    dog.start()
    for _ in range(15):
        dog.beat()
        time.sleep(0.05)
    dog.stop()
    assert not list(tmp_path.glob("stall-*.log"))


def test_old_reports_are_pruned(tmp_path):
    for i in range(stall.KEEP + 4):
        (tmp_path / f"stall-2026010{i % 10}-0000{i:02d}.log").write_text("x")
    stall.Watchdog._prune(tmp_path)
    assert len(list(tmp_path.glob("stall-*.log"))) == stall.KEEP


def test_the_app_writes_a_report_when_the_screen_hangs(monkeypatch, tmp_path):
    monkeypatch.setenv("ACAPILOT_NO_WATCHDOG", "0")
    monkeypatch.setenv("ACAPILOT_STALL_SECONDS", "0.6")
    monkeypatch.setenv("ACAPILOT_CRASH_DIR", str(tmp_path))

    async def scenario():
        app = make_app()
        async with app.run_test(size=(150, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            time.sleep(1.6)       # this blocks the event loop, exactly like a hung screen
            assert await wait_until(pilot, lambda: bool(list(tmp_path.glob("stall-*.log"))), timeout=5)
    run(scenario)
    text = next(tmp_path.glob("stall-*.log")).read_text(encoding="utf-8")
    assert "stall report" in text and "screen: AppsScreen" in text and "azure calls so far" in text


def test_the_watchdog_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("ACAPILOT_NO_WATCHDOG", "1")
    assert not stall.enabled()
    monkeypatch.setenv("ACAPILOT_NO_WATCHDOG", "0")
    assert stall.enabled()
