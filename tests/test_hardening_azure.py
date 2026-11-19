"""Hardening of the Azure layer: no blind write retries, safe set_env, reconnecting log streams, Log Analytics."""
import json
import threading
from types import SimpleNamespace

import pytest
import requests
from test_ui import make_app, run, wait_until
from textual.widgets import DataTable

from acapilot import loganalytics as la
from acapilot.azure import AzureClient, AzureError, AzureWriteUncertain, ThrottledError
from acapilot.models import AppInfo
from acapilot.ui.logs import LogScreen


class R:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._payload, self.headers = status, payload or {}, headers or {}
        self.text = json.dumps(self._payload)

    def json(self):
        return self._payload


def make(responses):
    """AzureClient whose HTTP session answers from `responses` in order and records every request."""
    az = AzureClient.__new__(AzureClient)
    az.calls = az.throttled = 0
    az._auth = lambda: {"Authorization": "Bearer t"}
    az._lock = threading.Lock()
    az._token = "stale"
    items, az.sent = list(responses), []

    def request(method, url, **kw):
        az.sent.append((method, url, kw))
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    az._http = SimpleNamespace(request=request)
    return az


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr("acapilot.azure.time.sleep", waits.append)
    return waits


# ---- 1. writes are not retried blindly -------------------------------------------------------------------------
@pytest.mark.parametrize("method", ["POST", "PATCH", "PUT", "DELETE"])
def test_write_network_error_is_not_retried_and_says_it_may_have_applied(method):
    az = make([requests.ReadTimeout("read timed out"), R(200)])
    with pytest.raises(AzureWriteUncertain, match="may have been applied - re-read before trying again"):
        az._call(method, "u")
    assert len(az.sent) == 1 and az.sent[0][2]["timeout"] == (8, 60)


def test_write_that_never_connected_is_a_plain_error_not_uncertain():
    az = make([requests.exceptions.ConnectTimeout("connect timed out")])
    with pytest.raises(AzureError) as info:
        az._call("PATCH", "u")
    assert not isinstance(info.value, AzureWriteUncertain) and "nothing was sent" in str(info.value)
    assert len(az.sent) == 1


@pytest.mark.parametrize("status", [500, 502, 504])
def test_write_5xx_is_uncertain_and_not_retried(status):
    az = make([R(status, {"error": {"code": "Gateway", "message": "upstream"}}), R(200)])
    with pytest.raises(AzureWriteUncertain, match=str(status)):
        az._call("POST", "u")
    assert len(az.sent) == 1


def test_write_503_without_retry_after_is_uncertain():
    az = make([R(503), R(200)])
    with pytest.raises(AzureWriteUncertain):
        az._call("PATCH", "u")
    assert len(az.sent) == 1


def test_write_is_retried_on_429_and_on_503_with_retry_after(no_sleep):
    az = make([R(429, headers={"Retry-After": "2"}), R(503, headers={"Retry-After": "1"}), R(200, {"ok": 1})])
    assert az._call("PATCH", "u").json() == {"ok": 1}
    assert len(az.sent) == 3
    assert any(2 <= w <= 2.3 for w in no_sleep) and any(1 <= w <= 1.3 for w in no_sleep)   # Retry-After honoured


def test_write_503_with_retry_after_on_the_last_try_is_a_plain_error():
    az = make([R(503, headers={"Retry-After": "1"})] * 2)
    with pytest.raises(AzureError) as info:
        az._call("POST", "u", retries=1)
    assert not isinstance(info.value, AzureWriteUncertain)


def test_get_keeps_retrying_network_errors_and_5xx_with_the_short_timeout():
    az = make([requests.ConnectionError("reset"), R(502), R(200, {"ok": 1})])
    assert az._call("GET", "u").json() == {"ok": 1}
    assert len(az.sent) == 3 and all(kw["timeout"] == (8, 20) for _m, _u, kw in az.sent)


def test_read_only_posts_keep_the_read_retries():
    az = make([R(503), R(200, {"data": [{"id": 1}]})])
    assert az.graph("Resources", ["s"]) == [{"id": 1}]
    az = make([requests.ConnectionError("reset"), R(200, {"value": [{"name": "a", "value": "1"}]})])
    assert az.list_secrets("/id") == {"a": "1"}
    assert az.sent[0][2]["timeout"] == (8, 20)


def test_restart_start_stop_are_writes():
    for action in ("start_app", "stop_app"):
        az = make([requests.ConnectionError("reset")])
        with pytest.raises(AzureWriteUncertain):
            getattr(az, action)("/id")
    az = make([requests.ConnectionError("reset")])
    with pytest.raises(AzureWriteUncertain):
        az.restart_revision("/id", "rev1")


# ---- 2. set_env ------------------------------------------------------------------------------------------------
CONTAINERS = [{"name": "web", "image": "i", "env": [{"name": "A", "value": "1"}]}, {"name": "side", "image": "j"}]


def env_client(current):
    az = AzureClient.__new__(AzureClient)
    az.sent = []

    def call(method, url, **kw):
        az.sent.append((method, url, kw))
        return R(200, {"properties": {"template": {"revisionSuffix": "v2", "containers": json.loads(
            json.dumps(current))}}})
    az._call = call
    return az


def test_set_env_clears_the_revision_suffix_so_azure_names_a_new_revision():
    az = env_client(CONTAINERS)
    az.set_env("/id", "web", [{"name": "A", "value": "2"}])
    method, _url, kw = az.sent[-1]
    template = kw["json"]["properties"]["template"]
    assert method == "PATCH" and "revisionSuffix" in template and template["revisionSuffix"] is None
    assert json.dumps(kw["json"]).count('"revisionSuffix": null') == 1   # JSON null, not "" and not "v2"
    assert [c["name"] for c in template["containers"]] == ["web", "side"]
    assert template["containers"][0]["env"] == [{"name": "A", "value": "2"}]


def test_set_env_refuses_when_the_app_changed_in_azure_meanwhile():
    changed = json.loads(json.dumps(CONTAINERS))
    changed[1]["image"] = "j:new"
    az = env_client(changed)
    with pytest.raises(AzureError, match="Changed in Azure meanwhile"):
        az.set_env("/id", "web", [{"name": "A", "value": "2"}], expected_containers=CONTAINERS)
    assert [m for m, _u, _kw in az.sent] == ["GET"]   # nothing was written


def test_set_env_with_matching_expected_containers_writes_and_leaves_them_alone():
    expected = json.loads(json.dumps(CONTAINERS))
    az = env_client(CONTAINERS)
    az.set_env("/id", "web", [{"name": "B", "value": "x"}], expected_containers=expected)
    assert [m for m, _u, _kw in az.sent] == ["GET", "PATCH"]
    assert expected == CONTAINERS


# ---- 3. log streams reconnect -----------------------------------------------------------------------------------
def broken(lines, error):
    def gen():
        yield from lines
        raise error
    return gen()


def offline_screen():
    screen = LogScreen(AppInfo(id="/id", name="web", env="e", rg="rg", sub="s", location="x", prov="", running="",
                               latest="", ready="", fqdn="", event_stream=""), "rev", "rep", "c")
    waits = []
    screen._stop = SimpleNamespace(is_set=lambda: False, wait=lambda s: waits.append(s) or False, set=lambda: None)
    return screen, waits


def plain(screen):
    return [t.plain for t, _lvl, _src in screen._pending]


def test_stream_reconnects_with_backoff_and_gives_up_after_five_tries():
    screen, waits = offline_screen()
    opened = []

    def reopen():
        opened.append(1)
        return broken([], AzureError("still down")), lambda: None, "replica endpoint"
    reason = screen._follow(reopen, broken(['{"Log": "one"}'], AzureError("log stream disconnected: reset")), "app")
    assert reason == "still down" and waits == [2, 5, 10, 30, 30] and len(opened) == 5
    text = plain(screen)
    assert any("stream interrupted: log stream disconnected: reset - reconnecting in 2s" in t for t in text)
    assert any("stream interrupted: still down - reconnecting in 30s" in t for t in text)


def test_stream_that_reconnects_and_then_ends_normally_reports_no_failure():
    screen, waits = offline_screen()
    reason = screen._follow(lambda: (iter(["after"]), lambda: None, "app event stream"),
                            broken(["before"], requests.ConnectionError("reset")), "app")
    assert reason == "" and waits == [2] and screen.source == "app event stream"
    assert any("reconnected via app event stream" in t for t in plain(screen))


def test_failed_reopen_counts_as_a_try():
    screen, waits = offline_screen()
    attempts = iter([AzureError("no token"), (iter(["ok"]), lambda: None, "x")])

    def reopen():
        item = next(attempts)
        if isinstance(item, Exception):
            raise item
        return item
    assert screen._follow(reopen, broken([], AzureError("cut")), "system") == ""
    assert waits == [2, 5] and screen.system_source == "x"


def test_closed_screen_stops_reconnecting():
    screen, waits = offline_screen()
    screen._stop = SimpleNamespace(is_set=lambda: bool(waits), wait=lambda s: waits.append(s) or True,
                                   set=lambda: None)
    assert screen._follow(lambda: pytest.fail("must not reopen"), broken([], AzureError("cut")), "app") == ""
    assert waits == [2]


def test_log_screen_shows_interruption_reconnects_and_final_reason(monkeypatch):
    monkeypatch.setattr(LogScreen, "RECONNECT_DELAYS", (0,))
    monkeypatch.setattr(LogScreen, "RECONNECT_TRIES", 2)

    async def scenario():
        app = make_app()
        opened = []

        def log_stream(*a, **k):
            opened.append(1)
            if len(opened) == 1:
                return broken(["first line"], AzureError("log stream disconnected: reset")), lambda: None, "rest"
            return broken([], AzureError("gone for good")), lambda: None, "rest"
        app.az.log_stream = log_stream
        app.az.system_stream = lambda *a, **k: (iter(()), lambda: None, "test")
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: app.screen.query_one("#apps", DataTable).row_count > 0)
            await pilot.press("l")
            assert await wait_until(pilot, lambda: isinstance(app.screen, LogScreen))
            screen = app.screen
            lines = lambda: [t.plain for t, _l, _s in screen.history]  # noqa: E731
            assert await wait_until(pilot, lambda: any("stream ended: gone for good" in x for x in lines()))
            text = "\n".join(lines())
            assert "stream interrupted: log stream disconnected: reset - reconnecting in 0s" in text
            assert "first line" in text and len(opened) == 3
            assert not any("Error" in str(n.message) for n in app.notification_history)
    run(scenario)


# ---- follow streams have no read timeout -----------------------------------------------------------------------
class Session:
    def __init__(self):
        self.kw = None

    def get(self, url, **kw):
        self.kw = kw
        return SimpleNamespace(status_code=200, iter_lines=lambda: iter([b"x"]), close=lambda: None)


def test_follow_stream_has_no_read_timeout_but_one_off_reads_do():
    sess = Session()
    AzureClient._open_rest_stream(sess, "https://h/p", "t", "c", 5, "json")
    assert sess.kw["timeout"] == (15, None)
    AzureClient._open_rest_stream(sess, "https://h/p?follow=false", "t", "c", 5, "json")
    assert sess.kw["timeout"] == (15, 60)


# ---- 4. Log Analytics columns and timestamps -------------------------------------------------------------------
def test_classic_system_query_projects_type_s_as_the_event_level():
    kql = la.build_query("system", "cl", "web", tail=5)
    assert "EventType = tostring(column_ifexists('Type_s', ''))" in kql
    assert "Reason = tostring(column_ifexists('Reason_s', ''))" in kql
    assert kql.index("| project") < kql.index("| order by")
    console = la.build_query("console", "std", "web", tail=5)
    assert "Log = tostring(column_ifexists('Log', ''))" in console and "EventType" not in console


def test_system_line_level_comes_from_the_s_column_not_the_table_name():
    # The answer to the projected query: the built-in Type column is not there any more.
    doc = {"tables": [{"columns": [{"name": n} for n in ("TimeGenerated", "Log", "EventType", "Reason")],
                       "rows": [["2026-10-15T10:00:00Z", "probe failed", "Warning", "ProbeFailed"]]}]}
    line = json.loads(la.system_line(la.parse_response(doc)[0]))
    assert line["Type"] == "Warning" and line["Reason"] == "ProbeFailed" and line["Msg"] == "probe failed"
    # Without projection Type_s and Type collided after stripping _s; a table name is never shown as a level.
    assert json.loads(la.system_line({"Type": "ContainerAppSystemLogs_CL"}))["Type"] == ""


def test_parse_time_reads_log_analytics_stamps():
    a = la.parse_time("2026-10-15T10:00:00Z")
    assert la.parse_time("2026-10-15T10:00:00.1234567Z") > a
    assert la.parse_time("2026-10-15T12:00:00+02:00") == a
    assert la.parse_time("nonsense") is None


def test_dedupe_compares_times_not_text():
    d = la.Dedupe()
    whole = {"TimeGenerated": "2026-10-15T10:00:00Z", "Log": "a"}
    half = {"TimeGenerated": "2026-10-15T10:00:00.5Z", "Log": "b"}
    # As text "...00Z" sorts after "...00.5Z", which used to drop the newer row.
    assert d.fresh([whole, half]) == [whole, half] and d.last == "2026-10-15T10:00:00.5Z"
    assert d.fresh([whole, half]) == []
    later = {"TimeGenerated": "2026-10-15T10:00:00.5000001Z", "Log": "c"}
    assert d.fresh([half, later]) == [later]


# ---- 5. workspace cache and Log Analytics throttling ----------------------------------------------------------
GUID = "11111111-2222-3333-4444-555555555555"


def la_client(answers):
    az = AzureClient.__new__(AzureClient)
    az._lock, az.calls, az.arm = threading.Lock(), 0, []
    az._cred = SimpleNamespace(get_token=lambda scope: SimpleNamespace(token="la", expires_on=2**40))
    items = list(answers)
    az.posts = []

    def post(url, **kw):
        az.posts.append(kw)
        status, body, headers = items.pop(0)
        return SimpleNamespace(status_code=status, text=json.dumps(body), json=lambda: body, headers=headers)
    az._http = SimpleNamespace(post=post)

    def call(method, url, **kw):
        az.arm.append(url)
        if "managedEnvironments" in url:
            return R(200, {"properties": {"appLogsConfiguration": {
                "destination": "log-analytics", "logAnalyticsConfiguration": {"customerId": GUID}}}})
        return R(200, {"properties": {"managedEnvironmentId": "/subscriptions/s/managedEnvironments/env"}})
    az._call = call
    return az


def test_la_workspace_cache_is_checked_before_reading_the_app():
    az = la_client([])
    app = AppInfo(id="/subscriptions/s/containerApps/web", name="web", env="e", rg="rg", sub="s", location="x",
                  prov="", running="", latest="", ready="", fqdn="", event_stream="")
    assert az._la_workspace(app) == GUID and len(az.arm) == 2
    assert az._la_workspace(app) == GUID and len(az.arm) == 2   # no ARM call at all the second time


def test_la_query_backs_off_on_429_through_the_shared_gate(no_sleep):
    ok = {"tables": [{"columns": [{"name": "TimeGenerated"}], "rows": [["t"]]}]}
    az = la_client([(429, {"error": {"code": "Throttled"}}, {"Retry-After": "3"}), (200, ok, {})])
    assert az._la_query(GUID, "T") == [{"TimeGenerated": "t"}]
    assert len(az.posts) == 2 and 3 <= no_sleep[0] <= 3.3
    assert az.throttled == 1 and az.throttled_recently() and az._request_gate.limit < az._request_gate.max


def test_la_query_gives_up_with_throttled_error():
    az = la_client([(429, {"error": {"code": "Throttled", "message": "slow"}}, {})] * 4)
    with pytest.raises(ThrottledError):
        az._la_query(GUID, "T")
    assert len(az.posts) == 4
