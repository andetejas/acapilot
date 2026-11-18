"""AzureClient request core: retries, auth expiry, paging, caches and partial Resource Graph failures."""
import threading

import pytest
import requests

from acapilot.azure import (
    AdaptiveGate,
    AuthExpiredError,
    AzureClient,
    AzureError,
    CliMissingError,
    ThrottledError,
    auth_problem,
    graph_resilient,
)


class R:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._payload, self.headers = status, payload or {}, headers or {}
        self.text = str(self._payload)

    def json(self):
        return self._payload


def make(responses):
    az = AzureClient.__new__(AzureClient)
    az.calls = az.throttled = 0
    az._auth = lambda: {"Authorization": "Bearer t"}
    az._lock = threading.Lock()
    az._token = "stale"
    items = list(responses)

    def request(method, url, **kw):
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    az._http = type("S", (), {"request": staticmethod(request)})()
    return az


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr("acapilot.azure.time.sleep", waits.append)
    return waits


def test_5xx_is_retried_with_backoff(no_sleep):
    az = make([R(503), R(502), R(200, {"ok": 1})])
    assert az._call("GET", "u").json() == {"ok": 1}
    assert az.calls == 3 and az.throttled == 0 and len(no_sleep) == 2


def test_retry_after_header_seconds_and_http_date(no_sleep):
    az = make([R(429, headers={"Retry-After": "3"}), R(200)])
    az._call("GET", "u")
    assert 3 <= no_sleep[0] <= 3.3
    az2 = make([])
    assert 0 <= az2._retry_after(R(429, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}), 1) < 62
    assert az2._retry_after(R(429, headers={"Retry-After": "junk"}), 2) >= 4
    assert az2._retry_after(R(429, headers={"Retry-After": "9999"}), 0) <= 60.25


def test_throttled_after_all_retries(no_sleep):
    az = make([R(429)] * 3)
    with pytest.raises(AzureError):
        az._call("GET", "u", retries=2)
    assert az.throttled == 3 and az.throttled_recently()
    assert az._request_gate.limit < az._request_gate.max


def test_429_without_retries_raises_throttled_error():
    with pytest.raises(ThrottledError):
        make([R(429, {"error": {"code": "TooMany", "message": "slow"}})])._call("GET", "u", retries=0)


def test_401_raises_auth_expired_and_clears_token():
    az = make([R(401, {"error": {"code": "ExpiredAuthenticationToken", "message": "token expired"}})])
    with pytest.raises(AuthExpiredError, match="sign-in has expired"):
        az._call("GET", "u")
    assert az._token is None
    az = make([R(401, {"error": {"code": "X", "message": "plain"}})])
    with pytest.raises(AuthExpiredError, match="401 X: plain"):
        az._call("GET", "u")


def test_other_4xx_and_network_errors(no_sleep):
    with pytest.raises(AzureError, match="404 NotFound"):
        make([R(404, {"error": {"code": "NotFound", "message": "gone"}})])._call("GET", "u")
    with pytest.raises(AzureError, match="Network error: down"):
        make([requests.ConnectionError("down")] * 2)._call("GET", "u", retries=1)


def test_quota_headers_pause_without_marking_throttled():
    az = make([R(200, headers={"x-ms-ratelimit-remaining-subscription-reads": "5",
                               "x-ms-user-quota-remaining": "0", "x-ms-user-quota-resets-after": "00:00:02"})])
    az._call("GET", "u")
    assert az._throttle_until > 0 and not az.throttled_recently()


def test_adaptive_gate():
    gate = AdaptiveGate(8)
    assert gate.max == 8 and AdaptiveGate(0).max == 1 and AdaptiveGate(100).max == 32
    gate.throttled()
    assert gate.limit == 4
    gate.throttled(), gate.throttled(), gate.throttled()
    assert gate.limit == 1
    for _ in range(AdaptiveGate.GROW_AFTER):
        gate.succeeded()
    assert gate.limit == 2
    with gate:
        assert gate.active == 1
    assert gate.active == 0


def test_list_pages_and_loop_protection():
    az = make([R(200, {"value": [1], "nextLink": "https://n2"}), R(200, {"value": [2]})])
    assert az._list("/x") == [1, 2]
    az = make([R(200, {"value": [1], "nextLink": "https://n"}), R(200, {"value": [2], "nextLink": "https://n"}),
               R(200, {"value": [3]})])
    with pytest.raises(AzureError, match="repeated pagination"):
        az._list("/x")


def test_list_row_and_page_limits(monkeypatch):
    monkeypatch.setattr(AzureClient, "MAX_ROWS", 2)
    with pytest.raises(AzureError, match="exceeded 2 rows"):
        make([R(200, {"value": [1, 2, 3]})])._list("/x")
    monkeypatch.setattr(AzureClient, "MAX_PAGES", 1)
    with pytest.raises(AzureError, match="exceeded 1 pages"):
        make([R(200, {"value": [1], "nextLink": "https://n"})])._list("/x")


def test_subscriptions_cache_and_filter():
    az = make([R(200, {"value": [{"state": "Enabled", "id": "a"}, {"state": "Disabled", "id": "b"}]})])
    az._subscriptions_lock, az._subscriptions_cache = threading.Lock(), None
    first = az.subscriptions()
    assert [s["id"] for s in first] == ["a"]
    assert az.subscriptions() is first     # cached: no second response available, would IndexError
    az._subscriptions_cache = (az._subscriptions_cache[0] - 1000, first)
    az._http = type("S", (), {"request": staticmethod(lambda *a, **k: R(200, {"value": []}))})()
    assert az.subscriptions() == []


def test_graph_paging_and_wrappers():
    az = make([R(200, {"data": [1], "$skipToken": "s1"}), R(200, {"data": [2]})])
    assert az.graph("q", ["s"]) == [1, 2]
    az = make([R(200, {"data": [1], "$skipToken": "s"}), R(200, {"data": [2], "$skipToken": "s"})])
    with pytest.raises(AzureError, match="repeated Resource Graph"):
        az.graph("q", ["s"])
    az = make([R(200, {"value": [{"name": "g"}, {"name": ""}]})])
    assert az.resource_groups("s") == ["g"]
    az = make([R(200, {"value": [{"name": "n", "value": "v"}, {"name": "e"}]})])
    assert az.list_secrets("/id") == {"n": "v", "e": ""}
    assert make([R(200, {"a": 1})]).app("/id") == {"a": 1}
    assert make([R(200, {"value": [1]})]).revisions("/id") == [1]
    assert make([R(200, {"value": [1]})]).replicas("/id", "r") == [1]
    make([R(200)]).restart_revision("/id", "r")


def test_auth_problem_classification():
    assert auth_problem("Azure CLI not found on path") == "cli-missing"
    assert auth_problem("AADSTS70043 token expired") == "expired"
    assert auth_problem("") == "" and auth_problem("weird") == ""


class FakeGraph:
    def __init__(self, behaviour):
        self.behaviour, self.calls = behaviour, []

    def graph(self, query, subs):
        self.calls.append(list(subs))
        result = self.behaviour(subs)
        if isinstance(result, Exception):
            raise result
        return result


def test_graph_resilient_partial_failure():
    def behaviour(subs):
        if len(subs) > 1:
            return AzureError("403 AuthorizationFailed")
        return AzureError("SubscriptionNotFound") if subs == ["bad"] else [f"row-{subs[0]}"]
    rows, failed = graph_resilient(FakeGraph(behaviour), "q", ["a", "bad", "b"])
    assert sorted(rows) == ["row-a", "row-b"] and list(failed) == ["bad"]


def test_graph_resilient_total_failure_and_passthrough():
    with pytest.raises(AzureError, match="403 forbidden"):
        graph_resilient(FakeGraph(lambda s: AzureError("403 forbidden")), "q", ["a", "b"])
    for exc in (ThrottledError("t"), AuthExpiredError("a"), CliMissingError("c")):
        with pytest.raises(type(exc)):
            graph_resilient(FakeGraph(lambda s, e=exc: e), "q", ["a", "b"])
    with pytest.raises(AzureError, match="syntax"):      # bad query: not an access problem
        graph_resilient(FakeGraph(lambda s: AzureError("syntax error")), "q", ["a", "b"])
    with pytest.raises(AzureError):                      # single subscription: nothing to split
        graph_resilient(FakeGraph(lambda s: AzureError("403 Forbidden")), "q", ["a"])
    assert graph_resilient(FakeGraph(lambda s: ["r"]), "q", ["a", "b"]) == (["r"], {})

    def behaviour(subs):
        return AzureError("403 Forbidden") if len(subs) > 1 else ThrottledError("slow")
    with pytest.raises(ThrottledError):
        graph_resilient(FakeGraph(behaviour), "q", ["a", "b"])
