"""Reliability: crash safety net, sign-in expiry, per-subscription fallback, watchdog and tolerant config."""
import asyncio
import time
from types import SimpleNamespace

import pytest
from test_ui import wait_until
from textual.widgets import DataTable

from acapilot import config as config_mod
from acapilot import crash
from acapilot.azure import (
    AuthExpiredError,
    AzureClient,
    AzureError,
    CliMissingError,
    ThrottledError,
    auth_problem,
    graph_resilient,
)
from acapilot.config import Config
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot


def make_app(az=None, **cfg):
    return Acapilot(az or MockAzure(), "", [], 30, 8, "sh", True, "auto", config=Config(**cfg))


def apps_ready(app):
    """The apps screen finished a whole refresh: list read, every status read, no worker running."""
    screen = app.screen
    return (bool(getattr(screen, "all_apps", None)) and screen._loaded_at and not screen._busy_since
            and screen.pending == 0)


# ---- crash safety net -----------------------------------------------------------------------------------
def test_crash_log_has_the_traceback_but_no_secrets(tmp_path):
    def boom():
        headers = {"Authorization": "Bearer eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2ln"}  # noqa: F841
        raise RuntimeError("failed with AccountKey=abc123secret== and Bearer abc.def.ghi")
    try:
        boom()
    except RuntimeError as caught:
        exc = caught
        path = crash.write_crash_log(exc, {"screen": "AppsScreen"}, folder=tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "RuntimeError" in text and "in boom" in text and "screen: AppsScreen" in text
    assert "abc123secret" not in text and "abc.def.ghi" not in text and "eyJhbGciOi" not in text
    message = crash.friendly_message(exc, path)
    assert str(path) in message and "abc123secret" not in message


def test_only_the_newest_crash_logs_are_kept(tmp_path):
    for i in range(crash.KEEP + 3):
        (tmp_path / f"crash-2026010{i:02d}.log").write_text("x")
    crash._prune(tmp_path)
    assert len(list(tmp_path.glob("crash-*.log"))) == crash.KEEP


def test_an_error_inside_the_ui_writes_a_crash_log_and_a_short_message(tmp_path, monkeypatch, capfd):
    monkeypatch.setenv("ACAPILOT_CRASH_DIR", str(tmp_path))

    async def scenario():
        app = make_app()
        with pytest.raises(ZeroDivisionError):
            async with app.run_test(size=(140, 40)) as pilot:
                assert await wait_until(pilot, lambda: app.screen.query("#apps")), "apps screen never shown"
                app.call_later(lambda: 1 / 0)
                assert await wait_until(pilot, lambda: app.crash_log is not None)
        return app
    app = asyncio.run(scenario())
    assert app.return_code == 1 and app.crash_log and app.crash_log.exists()
    assert "ZeroDivisionError" in app.crash_log.read_text(encoding="utf-8")
    shown = " ".join(capfd.readouterr())            # printed when the app exits
    flat = "".join(shown.split())                    # the terminal may wrap the long path
    assert "unexpected error" in shown and app.crash_log.name in flat
    assert "Traceback" not in shown                  # no wall of traceback with local variables


# ---- sign-in -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, kind", [
    ("AADSTS700082: The refresh token has expired due to inactivity.", "expired"),
    ("ERROR: Please run 'az login' to setup account.", "expired"),
    ("Azure CLI not found on path", "cli-missing"),
    ("(InvalidAuthenticationToken) The access token is invalid.", "expired"),
    ("(ResourceNotFound) The resource was not found", ""),
])
def test_auth_problems_are_recognised(text, kind):
    assert auth_problem(text) == kind


def test_expired_sign_in_is_reported_once_and_not_retried_every_call():
    calls = []

    class Cred:
        def get_token(self, scope):
            calls.append(scope)
            raise Exception("AADSTS700082: The refresh token has expired due to inactivity.")
    az = AzureClient.__new__(AzureClient)
    import threading
    az._lock, az._token, az._cred = threading.Lock(), None, Cred()
    with pytest.raises(AuthExpiredError):
        az._auth()
    with pytest.raises(AuthExpiredError):
        az._auth()
    assert len(calls) == 1                       # the second call did not start the Azure CLI again
    az.reset_auth()
    with pytest.raises(AuthExpiredError):
        az._auth()
    assert len(calls) == 2


def test_a_401_from_azure_means_sign_in_again():
    az = AzureClient.__new__(AzureClient)
    import threading
    az._lock, az._token = threading.Lock(), SimpleNamespace(token="t", expires_on=time.time() + 3600)
    az.calls, az.throttled = 0, 0
    az._http = SimpleNamespace(request=lambda *a, **k: SimpleNamespace(
        status_code=401, headers={}, text='{"error": {"code": "ExpiredAuthenticationToken", "message": "expired"}}',
        json=lambda: {"error": {"code": "ExpiredAuthenticationToken", "message": "The token is expired"}}))
    with pytest.raises(AuthExpiredError):
        az._call("GET", "https://management.azure.com/x")
    assert az._token is None


def test_the_apps_screen_shows_a_sign_in_banner_and_keeps_the_last_data():
    class Expiring(MockAzure):
        expired = False

        def graph(self, query, subs):
            if self.expired:
                raise AuthExpiredError("Your Azure sign-in has expired or is missing.")
            return super().graph(query, subs)

    async def scenario():
        az = Expiring()
        app = make_app(az)
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: apps_ready(app)), "apps never loaded"
            rows = app.screen.query_one("#apps", DataTable).row_count
            az.expired = True
            app.screen.load()
            assert await wait_until(pilot, lambda: app.auth_expired and not app.screen._busy_since
                                    and "sign-in expired" in str(app.screen.query_one("#statusbar").render()))
            assert app.auth_expired
            assert app.screen.query_one("#apps", DataTable).row_count == rows      # last known data stays
            assert "sign-in expired" in str(app.screen.query_one("#statusbar").render())
    asyncio.run(scenario())


# ---- one subscription failing ---------------------------------------------------------------------------
class GraphBySub:
    def __init__(self, broken=(), error=AzureError("(AuthorizationFailed) does not have authorization")):
        self.broken, self.error, self.calls = set(broken), error, []

    def graph(self, query, subs):
        self.calls.append(list(subs))
        if len(subs) > 1 and self.broken:
            raise self.error
        if subs[0] in self.broken:
            raise self.error
        return [{"id": f"app-in-{subs[0]}"}]


def test_one_inaccessible_subscription_does_not_hide_the_others():
    az = GraphBySub(broken={"s2"})
    rows, failed = graph_resilient(az, "q", ["s1", "s2", "s3"])
    assert sorted(r["id"] for r in rows) == ["app-in-s1", "app-in-s3"]
    assert list(failed) == ["s2"] and "authorization" in failed["s2"]


def test_query_errors_throttling_and_sign_in_are_not_retried_per_subscription():
    bad_query = GraphBySub(broken={"s1"}, error=AzureError("400 BadRequest: join is not supported"))
    with pytest.raises(AzureError):
        graph_resilient(bad_query, "q", ["s1", "s2"])
    assert len(bad_query.calls) == 1
    for error in (ThrottledError("429"), AuthExpiredError("expired"), CliMissingError("no az")):
        az = GraphBySub(broken={"s1"}, error=error)
        with pytest.raises(type(error)):
            graph_resilient(az, "q", ["s1", "s2"])
        assert len(az.calls) == 1
    everything = GraphBySub(broken={"s1", "s2"})
    with pytest.raises(AzureError):
        graph_resilient(everything, "q", ["s1", "s2"])


def test_the_apps_screen_names_the_failed_subscription():
    class OneSubBroken(MockAzure):
        def graph(self, query, subs):
            if len(subs) > 1:
                raise AzureError("(AuthorizationFailed) The client does not have authorization")
            if subs[0] == "0001-mock":
                raise AzureError("(AuthorizationFailed) The client does not have authorization")
            return super().graph(query, subs)

    async def scenario():
        app = make_app(OneSubBroken())
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: apps_ready(app) and app.screen.failed_subs), "apps never loaded"
            screen = app.screen
            assert list(screen.failed_subs) == ["0001-mock"]
            assert screen.query_one("#apps", DataTable).row_count > 0
            assert "1 subscription failed" in str(screen.query_one("#statusbar").render())
    asyncio.run(scenario())


# ---- watchdog -----------------------------------------------------------------------------------------------
def test_a_refresh_stuck_for_minutes_is_abandoned_and_started_again():
    async def scenario():
        app = make_app()
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: apps_ready(app)), "apps never loaded"
            screen = app.screen
            loaded_at = screen._loaded_at
            generation = screen._generation
            screen.pending = 5
            screen._busy_since = time.monotonic() - screen.WATCHDOG_SECONDS - 1
            screen._tick()
            assert screen._generation == generation + 1 and screen.pending == 0
            assert await wait_until(pilot, lambda: screen._loaded_at > loaded_at and apps_ready(app)), \
                "the new refresh never finished"
            assert screen._busy_since == 0.0 and screen.last_loaded      # the new refresh finished
    asyncio.run(scenario())


# ---- config -----------------------------------------------------------------------------------------------
def test_a_config_typo_never_stops_acapilot(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('refresh = "fast"\nparallel = 6\nlogs = "loud"\nshow_secret = false\nread_only = "*prod*"\n',
                    encoding="utf-8")
    cfg = config_mod.load(str(path))
    assert cfg.refresh == 30 and cfg.parallel == 6 and cfg.logs == "auto" and cfg.read_only == ["*prod*"]
    assert "unknown setting 'show_secret'" in cfg.note and "'refresh' should be a whole number" in cfg.note
    assert "'logs' should be one of" in cfg.note
