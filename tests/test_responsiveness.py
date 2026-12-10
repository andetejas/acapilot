"""The screen must keep answering while many Azure reads wait. Windows timers share a thread pool with the reads."""
import threading
import time

from test_ui import make_app, run, wait_until

from acapilot.executors import InFlight, SplitExecutor
from acapilot.mock import MockAzure


def list_loaded(app):
    screen = app.screen
    return bool(getattr(screen, '_loaded_at', 0)) and screen.pending == 0 and not screen._busy_since


def _timer_sleep():
    return "woke"


_timer_sleep.__module__ = "textual._win_sleep"    # what Textual's Windows timer sleep reports as its module


def test_timer_sleeps_get_a_thread_even_when_every_work_thread_is_blocked():
    pool = SplitExecutor(work_threads=2, timer_threads=4)
    release = threading.Event()
    blockers = [pool.submit(release.wait) for _ in range(2)]        # both work threads wait for "Azure"
    queued = pool.submit(lambda: "late")                              # a third read has to queue
    started = time.monotonic()
    assert pool.submit(_timer_sleep).result(timeout=2) == "woke"      # but a timer is served at once
    assert time.monotonic() - started < 1 and not queued.done()
    release.set()
    assert queued.result(timeout=2) == "late" and all(b.result(timeout=2) for b in blockers)
    pool.shutdown()


def test_a_single_shared_pool_would_starve_the_timer():
    """The failure this guards against: a plain pool with every thread blocked never runs the timer."""
    from concurrent.futures import ThreadPoolExecutor
    plain, release = ThreadPoolExecutor(max_workers=2), threading.Event()
    for _ in range(2):
        plain.submit(release.wait)
    assert not plain.submit(_timer_sleep).done()
    time.sleep(0.3)
    assert not plain.submit(_timer_sleep).done()
    release.set()
    plain.shutdown()


def test_in_flight_allows_one_at_a_time_and_gives_up_on_a_stuck_one():
    clock = [100.0]
    flight = InFlight(max_age=30)
    flight._clock = lambda: clock[0]
    assert flight.start() and not flight.start()
    flight.done()
    assert flight.start()
    clock[0] += 31
    assert flight.start()          # the earlier read never finished: do not block forever


def test_the_app_installs_the_split_executor():
    async def scenario():
        import asyncio
        app = make_app()
        async with app.run_test(size=(150, 40)) as pilot:
            assert await wait_until(pilot, lambda: list_loaded(app))
            assert isinstance(asyncio.get_running_loop()._default_executor, SplitExecutor)
    run(scenario)


def test_only_one_metrics_read_waits_for_azure_at_a_time():
    class Slow(MockAzure):
        def __init__(self):
            super().__init__()
            self.metric_calls, self.release = 0, threading.Event()

        def metrics(self, app_id, window="1h"):
            self.metric_calls += 1
            self.release.wait(5)
            return super().metrics(app_id, window)

    async def scenario():
        from acapilot.config import Config
        from acapilot.ui.app import Acapilot
        az = Slow()
        app = Acapilot(az, "dev", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(150, 40)) as pilot:
            assert await wait_until(pilot, lambda: list_loaded(app))
            screen = app.screen
            for _ in range(4):
                screen._insights.clear()
                screen._insights_for_selected()
                await pilot.pause(0.05)  # settle: checking that extra reads did NOT start
            assert await wait_until(pilot, lambda: az.metric_calls >= 1)
            assert az.metric_calls == 1, "later reads must wait for the first instead of piling up threads"
            az.release.set()
    run(scenario)


def test_an_older_status_pass_stops_reading_when_a_newer_one_starts():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(150, 40)) as pilot:
            assert await wait_until(pilot, lambda: list_loaded(app))
            screen, az = app.screen, app.az
            app.parallel = 2                     # fewer reading threads than apps, so some reads are still queued
            real, calls = az.revisions, []

            def revisions(app_id):
                calls.append(app_id)
                screen._status_run += 1          # a newer pass takes over while this one is running
                return real(app_id)

            az.revisions = revisions
            screen.fetch_statuses(refresh_all=True)
            assert await wait_until(pilot, lambda: len(calls) >= 1)
            await pilot.pause(0.6)  # settle: checking that the old pass did NOT keep reading
            total = len(screen._status_targets())
            assert len(calls) <= app.parallel + 1, f"the old pass kept reading: {len(calls)} of {total}"
    run(scenario)
