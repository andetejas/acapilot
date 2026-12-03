"""Restart / start / stop hardening: progress by app id, one watcher per app, interruptible waits, guards."""
from __future__ import annotations

from test_ui import make_app, run, type_into, wait_until
from textual.widgets import DataTable

from acapilot import evidence
from acapilot.constants import PENDING
from acapilot.ui import operations as ops
from acapilot.ui.app import LOG_BUFFER_APPS, LOG_BUFFER_REPLICAS
from acapilot.ui.apps import AppsScreen
from acapilot.ui.detail import AppScreen
from acapilot.ui.insights import InsightsScreen
from acapilot.ui.logs import LogScreen
from acapilot.ui.modals import ConfirmScreen, HelpScreen
from acapilot.ui.restart import OperationFlows

NAME = "demo-web"


def _fast(monkeypatch, restart=0.05, power=0.05):
    monkeypatch.setattr(OperationFlows, "RESTART_POLL", restart)
    monkeypatch.setattr(OperationFlows, "POWER_POLL", power)
    monkeypatch.setattr(OperationFlows, "WAIT_STEP", 0.05)


def _apps(app):
    return next(s for s in app.screen_stack if isinstance(s, AppsScreen))


def _find(screen, name, env):
    return next((a for a in screen.all_apps if a.name == name and a.env == env), None)


def _loaded(app, name, env):
    screen = app.screen
    if not isinstance(screen, AppsScreen):
        return False
    target = _find(screen, name, env)
    return (target is not None and target.status != PENDING
            and target.id in screen.query_one("#apps", DataTable).rows)


async def _select(app, pilot, name=NAME, env="demo-aca-dev"):
    assert await wait_until(pilot, lambda: _loaded(app, name, env), timeout=40)
    screen = app.screen
    target = _find(screen, name, env)
    table = screen.query_one("#apps", DataTable)
    table.move_cursor(row=table.get_row_index(target.id))
    assert await wait_until(pilot, lambda: screen._selected_id() == target.id)
    return screen, target


def _watchers(app):
    return [w for w in app.workers if w.group == "operation-watch" and not (w.is_finished or w.is_cancelled)]


def _row(app, app_id):
    return next(r for r in app.az.rows if r["id"] == app_id)


def _notes(app):
    return [e.text for e in app.notification_history]


async def _begin_stop(app, pilot, screen, target):
    """Stop that Azure accepts but does not finish until the test flips the row to Stopped."""
    await pilot.press("T")
    assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
    await pilot.press("y")
    assert await wait_until(pilot, lambda: app.screen is screen and len(_watchers(app)) == 1, timeout=30)
    assert app.operations.get(target.id).state == "stopping"


def _hold_stop(monkeypatch, app):
    monkeypatch.setattr(app.az, "stop_app", lambda app_id: None)


# ---- 1. progress by app id, across list refreshes
def test_tracker_is_pure_and_keyed_by_app_id():
    tracker = ops.OperationTracker()
    op = tracker.begin("/a", "stop", now=100.0)
    assert op.state == "stopping" and tracker.busy("/a") and not tracker.busy("/b")
    assert tracker.begin("/a", "start") is None, "one operation per app at a time"
    assert ops.observe_power(op, "Stopped", [], now=105.0) and op.state == "stopped" and "in 5s" in op.message
    assert not tracker.busy("/a") and tracker.begin("/a", "start", now=200.0).state == "starting"
    restart = tracker.begin("/b", "restart", "rev1", ["rev1-old"], 3, now=0.0)
    assert ops.expire(restart, now=ops.RESTART_TIMEOUT + 1) and restart.state == "failed"
    token, other = object(), object()
    assert tracker.claim_watch("/a", token, lambda w: True)
    assert not tracker.claim_watch("/a", other, lambda w: True)
    assert tracker.claim_watch("/a", other, lambda w: False), "a dead watcher can be replaced"
    tracker.release_watch("/a", token)
    assert tracker.watcher("/a") is other


def test_stop_progress_survives_list_refresh(monkeypatch):
    _fast(monkeypatch)

    async def scenario():
        app = make_app()
        _hold_stop(monkeypatch, app)
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _select(app, pilot)
            await _begin_stop(app, pilot, screen, target)
            old = screen.by_id[target.id]
            screen.load()
            assert await wait_until(pilot, lambda: screen.by_id[target.id] is not old, timeout=30)
            assert screen.by_id[target.id].restart_state == "stopping", "the new row object shows the progress"
            _row(app, target.id)["running"] = "Stopped"
            assert await wait_until(pilot, lambda: app.operations.get(target.id).state == "stopped", timeout=30)
            fresh = screen.by_id[target.id]
            assert await wait_until(pilot, lambda: fresh.restart_state == "stopped" and fresh.status == "STOPPED")
            note = str(screen.query_one("#apps", DataTable).get_cell(target.id, "detail"))
            assert note.startswith("stopped")
            assert await wait_until(pilot, lambda: not _watchers(app))
    run(scenario)


# ---- 2. exactly one watcher per app id
def test_help_and_detail_do_not_pile_up_watchers(monkeypatch):
    _fast(monkeypatch)

    async def scenario():
        app = make_app()
        _hold_stop(monkeypatch, app)
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _select(app, pilot)
            await _begin_stop(app, pilot, screen, target)
            for _ in range(4):
                await pilot.press("question_mark")
                assert await wait_until(pilot, lambda: isinstance(app.screen, HelpScreen))
                await pilot.press("escape")
                assert await wait_until(pilot, lambda: app.screen is screen)
                assert len(_watchers(app)) == 1
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            assert len(_watchers(app)) == 1
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: app.screen is screen)
            assert len(_watchers(app)) == 1
            assert app.operations.watcher(target.id) in _watchers(app)
    run(scenario)


def test_watcher_started_on_detail_ends_with_it_and_list_takes_over(monkeypatch):
    _fast(monkeypatch)

    async def scenario():
        app = make_app()
        _hold_stop(monkeypatch, app)
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _select(app, pilot)
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            detail = app.screen
            await pilot.press("T")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            await pilot.press("y")
            assert await wait_until(pilot, lambda: len(_watchers(app)) == 1, timeout=30)
            assert app.operations.watcher(target.id).node is detail
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: app.screen is screen)
            assert await wait_until(pilot, lambda: len(_watchers(app)) == 1
                                    and app.operations.watcher(target.id).node is screen)
            _row(app, target.id)["running"] = "Stopped"
            assert await wait_until(pilot, lambda: screen.by_id[target.id].status == "STOPPED", timeout=30)
    run(scenario)


# ---- 3. interruptible waits
def test_long_restart_wait_stops_promptly_when_cancelled(monkeypatch):
    _fast(monkeypatch, restart=600.0)

    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _select(app, pilot)
            await pilot.press("R")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            await pilot.press("y")
            assert await wait_until(pilot, lambda: len(_watchers(app)) == 1 and all(
                w.is_finished for w in app.workers if w.group == "operation"), timeout=30)
            worker = _watchers(app)[0]
            worker.cancel()
            # the thread itself must leave its loop (it releases the tracker on the way out), not only the task
            assert await wait_until(pilot, lambda: app.operations.watcher(target.id) is None, timeout=3), \
                "the 600 s wait was not interrupted"
            assert app.operations.get(target.id).state == "restarting"
    run(scenario)


def test_restart_is_confirmed_with_small_poll(monkeypatch):
    _fast(monkeypatch)

    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _select(app, pilot)
            await pilot.press("R")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert "PRODUCTION" not in app.screen.message
            await pilot.press("y")
            assert await wait_until(pilot, lambda: getattr(app.operations.get(target.id), "state", "") == "restarted",
                                    timeout=30)
            # The tracker changes first (watcher thread); the row on screen is updated a moment later on the UI
            # thread, so wait for it instead of checking at once (this failed on a slow Windows runner).
            assert await wait_until(pilot, lambda: screen.by_id[target.id].restart_state == "restarted", timeout=30)
            assert await wait_until(pilot, lambda: any(t.startswith("restarted") for t in _notes(app)))
    run(scenario)


# ---- 4. refuse while running; production warnings
def test_r_and_t_are_refused_while_an_operation_runs(monkeypatch):
    _fast(monkeypatch)

    async def scenario():
        app = make_app()
        _hold_stop(monkeypatch, app)
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _select(app, pilot)
            await _begin_stop(app, pilot, screen, target)
            def refused():
                return sum(e.count for e in app.notification_history if f"{NAME} is still stopping" in e.text)
            for count, key in enumerate(("R", "T"), 1):
                await pilot.press(key)
                assert await wait_until(pilot, lambda count=count: refused() >= count)
                assert app.screen is screen
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
            detail = app.screen
            for count, key in enumerate(("R", "T"), 3):
                await pilot.press(key)
                assert await wait_until(pilot, lambda count=count: refused() >= count)
                assert app.screen is detail
    run(scenario)


def _make_prod(app):
    for row in app.az.rows:
        if row["env"] == "demo-aca-dev":
            row["env"] = "demo-aca-prod"


def test_production_restart_and_shell_warn(monkeypatch):
    _fast(monkeypatch)

    async def scenario():
        app = make_app(read_only=[])
        _make_prod(app)
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _select(app, pilot, env="demo-aca-prod")
            await pilot.press("R")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert "demo-aca-prod looks like PRODUCTION" in app.screen.message
            await pilot.press("n")
            assert await wait_until(pilot, lambda: app.screen is screen)
            for key in ("x", "X"):
                await pilot.press(key)
                assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen), timeout=30)
                assert "shell" in app.screen.message and "PRODUCTION" in app.screen.message
                await pilot.press("y")
                assert await wait_until(pilot, lambda: app.screen is screen)
            assert await wait_until(pilot, lambda: sum("mock mode, would run" in t for t in _notes(app)) == 2)
            assert any("in this terminal" in t for t in _notes(app))
    run(scenario)


def test_shell_outside_production_does_not_ask(monkeypatch):
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, _ = await _select(app, pilot)
            await pilot.press("x")
            assert await wait_until(pilot, lambda: any("mock mode, would run" in t for t in _notes(app)), timeout=30)
            assert app.screen is screen
    run(scenario)


# ---- 5. :start / :stop honour the verb
async def _command(app, pilot, text):
    await pilot.press("colon")
    await type_into(pilot, "#filter", text)
    await pilot.press("enter")


def test_start_and_stop_commands_honour_the_verb(monkeypatch):
    _fast(monkeypatch)

    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, target = await _select(app, pilot)
            await _command(app, pilot, f"start {NAME}")
            assert await wait_until(pilot, lambda: any(f"{NAME} is already running" in t for t in _notes(app)))
            assert app.screen is screen
            await _command(app, pilot, f"stop {NAME}")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert app.screen.message.startswith("Stop app")
            await pilot.press("y")
            assert await wait_until(pilot, lambda: screen.by_id[target.id].status == "STOPPED", timeout=30)
            await _command(app, pilot, f"stop {NAME}")
            assert await wait_until(pilot, lambda: any(f"{NAME} is already stopped" in t for t in _notes(app)))
            assert app.screen is screen
            await _command(app, pilot, f"start {NAME}")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert app.screen.message.startswith("Start app")
            await pilot.press("n")
    run(scenario)


# ---- 6. scale-to-zero start
def test_scale_to_zero_is_started_with_no_replica():
    revisions = [{"name": "r1", "properties": {"active": True, "replicas": 0,
                                               "template": {"scale": {"minReplicas": 0}}}}]
    op = ops.begin("start", now=0.0)
    assert ops.observe_power(op, "Running", revisions, now=4.0) and op.state == "started"
    assert "scales to zero" in op.message
    pinned = [{"name": "r1", "properties": {"active": True, "replicas": 0,
                                            "template": {"scale": {"minReplicas": 1}}}}]
    op = ops.begin("start", now=0.0)
    assert not ops.observe_power(op, "Running", pinned, now=4.0) and op.state == "starting"


def test_scale_to_zero_app_starts_in_the_ui(monkeypatch):
    _fast(monkeypatch)
    name, env = "pricing-api", "demo-aca-qa"   # mock: minReplicas 0 and no replica

    async def scenario():
        app = make_app()
        for row in app.az.rows:
            if row["name"] == name and row["env"] == env:
                row["running"] = "Stopped"
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: _loaded(app, NAME, "demo-aca-dev"), timeout=40)
            await pilot.press("0")
            screen, target = await _select(app, pilot, name, env)
            assert target.status == "STOPPED"
            await pilot.press("T")
            assert await wait_until(pilot, lambda: isinstance(app.screen, ConfirmScreen))
            assert app.screen.message.startswith("Start app")
            await pilot.press("y")
            assert await wait_until(pilot, lambda: getattr(app.operations.get(target.id), "state", "") == "started",
                                    timeout=30)
            # the tracker flips first (watcher thread); the row on screen follows on the UI thread
            assert await wait_until(pilot, lambda: screen.by_id[target.id].replicas == 0
                                    and screen.by_id[target.id].status != "STOPPED", timeout=30)
    run(scenario)


# ---- 7. first_replica_then
def _slow_replicas(monkeypatch, app, seconds=0.4):
    import time
    original = app.az.replicas

    def slow(app_id, revision):
        time.sleep(seconds)
        return original(app_id, revision)
    monkeypatch.setattr(app.az, "replicas", slow)


def _picks_done(app):
    return all(w.is_finished for w in app.workers if w.group == "pick")


def test_l_l_m_does_not_stack_log_screens(monkeypatch):
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, _ = await _select(app, pilot)
            _slow_replicas(monkeypatch, app)
            await pilot.press("l", "l", "m")
            assert await wait_until(pilot, lambda: isinstance(app.screen, InsightsScreen))
            assert await wait_until(pilot, lambda: _picks_done(app), timeout=30)
            assert not any(isinstance(s, LogScreen) for s in app.screen_stack)
    run(scenario)


def test_l_l_opens_one_log_screen(monkeypatch):
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, _ = await _select(app, pilot)
            _slow_replicas(monkeypatch, app)
            await pilot.press("l", "l")
            assert await wait_until(pilot, lambda: isinstance(app.screen, LogScreen), timeout=30)
            assert await wait_until(pilot, lambda: _picks_done(app), timeout=30)
            assert sum(isinstance(s, LogScreen) for s in app.screen_stack) == 1
    run(scenario)


# ---- 8. r refreshes, help lists R, log buffers are capped
def test_r_refreshes_the_list_and_help_lists_restart(monkeypatch):
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            screen, _ = await _select(app, pilot)
            calls = []
            monkeypatch.setattr(screen, "load", lambda force=False: calls.append(force))
            await pilot.press("r")
            assert await wait_until(pilot, lambda: calls == [True])
    run(scenario)
    section = dict(HelpScreen.SECTIONS)["Apps list"]
    keys = {key for key, _ in section}
    assert {"R", "r", "T"} <= keys


def test_log_buffers_are_capped():
    app = make_app()
    store = app.log_buffers
    for i in range(LOG_BUFFER_APPS + 5):
        evidence.buffer_for(store, f"/app/{i}")
    assert len(store) == LOG_BUFFER_APPS and "/app/0" not in store and f"/app/{LOG_BUFFER_APPS + 4}" in store
    buffer = evidence.buffer_for(store, "/app/new")
    for i in range(LOG_BUFFER_REPLICAS + 3):
        buffer.add(f"replica-{i}", [f"line {i}"])
    assert len(buffer.replicas) == LOG_BUFFER_REPLICAS and "replica-0" not in buffer.replicas
    assert f"replica-{LOG_BUFFER_REPLICAS + 2}" in buffer.replicas
