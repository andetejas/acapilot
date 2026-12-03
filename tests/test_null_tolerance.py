"""Real Azure sends null where the offline demo sent an empty list or string (0.1.31: the replicas table stayed empty
because of "initContainers": null). These tests walk every screen with a mock that answers the way Azure does."""
import os

from test_ui import make_app, run, wait_until
from textual.widgets import DataTable
from textual.worker import Worker, WorkerState

from acapilot.mock import MockAzure, azure_shaped
from acapilot.ui.detail import AppScreen


def test_azure_shaped_turns_nested_empties_into_null_but_keeps_the_top_level():
    doc = {"a": [], "b": {}, "c": "", "d": 0, "e": False, "f": [1, {"g": [], "h": "x"}], "i": {"j": {}}}
    out = azure_shaped(doc)
    assert out == {"a": None, "b": None, "c": None, "d": 0, "e": False, "f": [1, {"g": None, "h": "x"}],
                   "i": {"j": None}}
    assert azure_shaped([]) == [] and azure_shaped({}) == {}      # the answer itself keeps its type
    assert doc["a"] == []                                          # the input is not changed


def test_mock_sends_nulls_when_asked(monkeypatch):
    plain = MockAzure(azure_nulls=False)
    shaped = MockAzure(azure_nulls=True)
    app_id = plain.rows[0]["id"]
    assert plain.revisions(app_id)[0]["properties"]["template"]["initContainers"] == []
    assert shaped.revisions(app_id)[0]["properties"]["template"]["initContainers"] is None
    assert isinstance(shaped.revisions(app_id), list)
    monkeypatch.setenv("ACAPILOT_MOCK_NULLS", "1")
    assert MockAzure().revisions(app_id)[0]["properties"]["template"]["initContainers"] is None
    monkeypatch.setenv("ACAPILOT_MOCK_NULLS", "0")
    assert MockAzure().revisions(app_id)[0]["properties"]["template"]["initContainers"] == []


def test_every_screen_opens_when_azure_sends_nulls(monkeypatch):
    """Apps list -> app -> describe -> why -> metrics -> compare -> logs, for healthy, idle, failing and unhealthy apps.
    No error notification and no background worker may fail."""
    worker_errors = []
    state = Worker.state

    def set_state(self, value):
        state.fset(self, value)
        if value == WorkerState.ERROR:
            worker_errors.append(f"{self.name}: {self.error!r}")
    monkeypatch.setattr(Worker, "state", property(state.fget, set_state))

    def idle(app):
        """No screen is still loading (follow-streams of the log screen run in the default group and are ignored)."""
        return not any(w.is_running and w.group != "default" for w in app.workers)

    async def settle(pilot, app):
        assert await wait_until(pilot, lambda: idle(app))

    async def to_list(pilot, app):
        for _ in range(4):
            if app.screen.query("#apps"):
                return
            await pilot.press("escape")
            await settle(pilot, app)
        assert app.screen.query("#apps")

    async def scenario():
        app = make_app()
        app.az = MockAzure(azure_nulls=True)
        problems: list[str] = []
        async with app.run_test(size=(180, 50)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            for row in (1, 2, 3, 5, 6):                       # up, idle, rev-fail, unhealthy, failed
                app.screen.query_one("#apps", DataTable).move_cursor(row=row)
                await pilot.press("enter")
                assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen)
                                        and "__loading__" not in {k.value for k in app.screen.query_one(
                                            "#replicas", DataTable).rows})
                for key in ("d", "w", "m"):                    # describe, why failing, metrics (from the app screen)
                    await pilot.press(key)
                    assert await wait_until(pilot, lambda: not isinstance(app.screen, AppScreen))
                    await settle(pilot, app)
                    await pilot.press("escape")
                    assert await wait_until(pilot, lambda: isinstance(app.screen, AppScreen))
                await pilot.press("escape")
                await to_list(pilot, app)
                for key in ("c", "l"):                         # compare and logs (from the apps list)
                    await pilot.press(key)
                    await settle(pilot, app)
                    await to_list(pilot, app)
                problems += [e.text for e in app.notification_history
                             if e.severity == "error" and e.text not in problems]
        assert not problems, problems
        assert not worker_errors, worker_errors
    run(scenario)
    assert os.environ.get("ACAPILOT_MOCK_NULLS", "") in ("", "0")
