"""The apps list must not read every app's revisions on every refresh: that is what causes Azure 429s."""
import asyncio
import time

from acapilot.config import Config
from acapilot.constants import PENDING
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot


class CountingMock(MockAzure):
    def __init__(self):
        super().__init__()
        self.revision_calls = 0
        self.recently = False

    def revisions(self, app_id):
        self.revision_calls += 1
        return super().revisions(app_id)

    def throttled_recently(self, window=120.0):
        return self.recently


def run(scenario):
    asyncio.run(scenario())


def test_refresh_reads_only_new_changed_or_stale_apps():
    async def scenario():
        az = CountingMock()
        app = Acapilot(az, "", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(3.0)
            screen = app.screen
            first = az.revision_calls
            assert first == len(az.rows), "the first load reads every app once"
            assert all(a.status != PENDING and a.checked_at for a in screen.all_apps)

            screen.load()                      # a normal refresh: nothing changed
            await pilot.pause(2.0)
            assert az.revision_calls == first, "unchanged healthy apps are not re-read"

            az.rows[0]["latest"] = "customer-portal--v99"   # a new deployment shows up in Resource Graph
            screen.load()
            await pilot.pause(2.0)
            assert az.revision_calls == first + 1, "only the changed app is re-read"

            screen.action_reload()             # r: read everything now
            await pilot.pause(3.0)
            assert az.revision_calls == first + 1 + len(az.rows)
    run(scenario)


def test_plan_spreads_healthy_rereads_and_rechecks_problems_sooner():
    async def scenario():
        az = CountingMock()
        app = Acapilot(az, "", [], 30, 8, "sh", True, "auto", config=Config(status_refresh=300))
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(3.0)
            screen = app.screen
            now = time.monotonic()
            for a in screen.all_apps:
                a.checked_at = now - 90          # read 90 s ago
            must, optional = screen._plan_status_reads()
            assert not must
            assert optional and all(a.status not in ("UP", "IDLE") for a in optional), \
                "after 90 s only apps with a problem are due (every 60 s); healthy ones wait ~5 min"
            for a in screen.all_apps:
                a.checked_at = now - 400
            must, optional = screen._plan_status_reads()
            assert len(optional) == len(screen.all_apps)
    run(scenario)


def test_throttling_keeps_the_last_known_status():
    async def scenario():
        az = CountingMock()
        app = Acapilot(az, "", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause(3.0)
            screen = app.screen
            before = {a.id: a.status for a in screen.all_apps}
            calls = az.revision_calls
            for a in screen.all_apps:
                a.checked_at = time.monotonic() - 1000   # everything is due
            az.recently = True                           # but Azure is throttling
            screen.fetch_statuses()
            await pilot.pause(1.5)
            assert az.revision_calls == calls, "optional re-reads are skipped while Azure throttles"
            assert {a.id: a.status for a in screen.all_apps} == before
            assert "Azure throttled" in str(screen.query_one("#statusbar").render())
    run(scenario)
