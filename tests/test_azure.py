"""Azure client behaviour: retries, errors, identity, status parsing."""
import base64
import json
import ssl
import threading

import pytest
import requests

from acapilot.azure import AdaptiveGate, AzureClient, AzureError, ThrottledError, _error_text


class FakeResponse:
    def __init__(self, status, payload=None, headers=None):
        self.status_code, self._payload = status, payload or {}
        self.headers = headers or {}
        self.text = json.dumps(self._payload)

    def json(self):
        return self._payload


def client(responses):
    az = AzureClient.__new__(AzureClient)
    az.calls = az.throttled = 0
    az._auth = lambda: {"Authorization": "Bearer invalid"}
    az._http = type("S", (), {"request": lambda self, *a, **kw: responses.pop(0)})()
    return az


def test_retries_throttling_then_succeeds(monkeypatch):
    monkeypatch.setattr("acapilot.azure.time.sleep", lambda s: None)
    az = client([FakeResponse(429, headers={"Retry-After": "1"}), FakeResponse(200, {"ok": True})])
    assert az._call("GET", "https://arm/x").json() == {"ok": True}
    assert az.calls == 2 and az.throttled == 1


def test_retry_after_milliseconds_is_honored(monkeypatch):
    waits = []
    monkeypatch.setattr("acapilot.azure.time.sleep", waits.append)
    az = client([FakeResponse(429, headers={"x-ms-retry-after-ms": "1500"}),
                 FakeResponse(200, {"ok": True})])
    assert az._call("GET", "https://arm/x").json() == {"ok": True}
    assert waits and 1.5 <= waits[0] <= 1.76


def test_auth_returns_bearer_token():
    az = AzureClient.__new__(AzureClient)
    az._lock = threading.Lock()
    az._token = type("Token", (), {"expires_on": 9_999_999_999, "token": "real-token"})()
    assert az._auth() == {"Authorization": "Bearer real-token"}


def test_gives_up_after_retries(monkeypatch):
    monkeypatch.setattr("acapilot.azure.time.sleep", lambda s: None)
    az = client([FakeResponse(503) for _ in range(4)])
    with pytest.raises(AzureError):
        az._call("GET", "https://arm/x")


def test_client_errors_are_not_retried(monkeypatch):
    monkeypatch.setattr("acapilot.azure.time.sleep", lambda s: None)
    az = client([FakeResponse(403, {"error": {"code": "Forbidden", "message": "no access"}})])
    with pytest.raises(AzureError) as exc:
        az._call("GET", "https://arm/x")
    assert "Forbidden" in str(exc.value) and az.calls == 1


def test_network_errors_become_azure_errors(monkeypatch):
    monkeypatch.setattr("acapilot.azure.time.sleep", lambda s: None)
    az = AzureClient.__new__(AzureClient)
    az.calls = az.throttled = 0
    az._auth = lambda: {"Authorization": "Bearer invalid"}
    def boom(*a, **kw):
        raise requests.RequestException("connection reset")
    az._http = type("S", (), {"request": lambda self, *a, **kw: boom()})()
    with pytest.raises(AzureError) as exc:
        az._call("GET", "https://arm/x")
    assert "Network error" in str(exc.value)


def test_error_text_uses_azure_message():
    resp = FakeResponse(404, {"error": {"code": "NotFound", "message": "no such app"}})
    assert "NotFound" in _error_text(resp) and "no such app" in _error_text(resp)


def test_ca_bundle_is_applied_to_http_session():
    az = AzureClient("C:/certs/company.pem")
    assert az._http.verify.endswith("company.pem")


def test_configured_ca_bundle_is_passed_to_az_processes(monkeypatch):
    from types import SimpleNamespace

    from acapilot.models import AppInfo

    az = AzureClient.__new__(AzureClient)
    az.ca_bundle = "C:/certs/company.pem"
    seen = {}
    monkeypatch.setattr("acapilot.azure.shutil.which", lambda _name: "az")
    monkeypatch.setattr("acapilot.azure.subprocess.run", lambda _cmd, **kwargs: (
        seen.update(kwargs) or SimpleNamespace(returncode=0, stdout='{"ok": true}', stderr="")
    ))
    app = AppInfo("id", "app", "dev", "rg", "sub", "loc", "", "", "", "", "", "")
    az._az_recent(app, "system", "", "", "", 10, 10)
    assert seen["env"]["REQUESTS_CA_BUNDLE"] == "C:/certs/company.pem"


def test_system_trust_adapter_is_used_for_https_by_default():
    az = AzureClient()
    adapter = az._http.get_adapter("https://management.azure.com/")
    assert isinstance(adapter, requests.adapters.HTTPAdapter)
    assert adapter._ssl_context.verify_mode == ssl.CERT_REQUIRED


def test_identity_reads_the_token_claims():
    claims = base64.urlsafe_b64encode(json.dumps({"upn": "me@example.com"}).encode()).decode().rstrip("=")
    az = AzureClient.__new__(AzureClient)
    az._auth = lambda: {"Authorization": f"Bearer eyJhbGciOiJub25lIn0.{claims}.sig"}
    assert az.identity() == "me@example.com"


def test_identity_never_raises():
    az = AzureClient.__new__(AzureClient)
    az._auth = lambda: {"Authorization": "Bearer invalid"}
    assert az.identity() == "-"


def test_parallel_setting_controls_concurrent_calls():
    assert AzureClient(max_concurrency=12)._request_gate.limit == 12
    assert AzureClient(max_concurrency=0)._request_gate.limit == 1
    assert AzureClient(max_concurrency=99)._request_gate.limit == 32
    assert AzureClient()._request_gate.limit == 4


def test_backoff_sleeps_without_holding_a_slot(monkeypatch):
    az = client([FakeResponse(503), FakeResponse(200, {"ok": True})])
    az._request_gate = AdaptiveGate(2)
    az._cooldown_lock, az._throttle_until = threading.Lock(), 0.0
    busy_during_sleep = []
    monkeypatch.setattr("acapilot.azure.time.sleep", lambda s: busy_during_sleep.append(az._request_gate.active))
    assert az._call("GET", "https://arm/x").json() == {"ok": True}
    assert busy_during_sleep == [0]


def test_adaptive_gate_halves_on_throttling_and_recovers():
    gate = AdaptiveGate(8)
    gate.throttled()
    assert gate.limit == 4
    for _ in range(3):
        gate.throttled()
    assert gate.limit == 1, "never below one call at a time"
    for _ in range(AdaptiveGate.GROW_AFTER):
        gate.succeeded()
    assert gate.limit == 2
    for _ in range(AdaptiveGate.GROW_AFTER * 20):
        gate.succeeded()
    assert gate.limit == 8, "grows back, but never past the configured --parallel"


def test_persistent_429_raises_throttled_error_and_narrows_the_gate(monkeypatch):
    monkeypatch.setattr("acapilot.azure.time.sleep", lambda s: None)
    az = client([FakeResponse(429, headers={"Retry-After": "1"}) for _ in range(4)])
    az._request_gate = AdaptiveGate(8)
    with pytest.raises(ThrottledError):
        az._call("GET", "https://arm/x")
    assert az.throttled == 4 and az._request_gate.limit == 1 and az.throttled_recently()


def test_low_remaining_reads_header_slows_down_before_429(monkeypatch):
    monkeypatch.setattr("acapilot.azure.time.sleep", lambda s: None)
    az = client([FakeResponse(200, {"ok": True}, headers={"x-ms-ratelimit-remaining-subscription-reads": "3"})])
    az._call("GET", "https://arm/x")
    assert az._throttle_until > 0, "paces itself before Azure refuses"
    assert not az.throttled_recently(), "pacing is not throttling: no warning without a real 429"


def test_resource_graph_quota_is_not_mistaken_for_throttling(monkeypatch):
    """Resource Graph allows 15 queries per 5 s, so a normal response says e.g. 14 remaining (was a false alarm)."""
    import time as real_time
    monkeypatch.setattr("acapilot.azure.time.sleep", lambda s: None)
    normal = {"x-ms-user-quota-remaining": "14", "x-ms-user-quota-resets-after": "00:00:05"}
    az = client([FakeResponse(200, {"ok": True}, headers=normal)])
    az._call("POST", "https://arm/graph")
    assert az._throttle_until == 0.0 and not az.throttled_recently()
    used_up = {"x-ms-user-quota-remaining": "0", "x-ms-user-quota-resets-after": "00:00:03"}
    az = client([FakeResponse(200, {"ok": True}, headers=used_up)])
    az._call("POST", "https://arm/graph")
    assert 2.5 < az._throttle_until - real_time.monotonic() <= 3.0, "waits for the window to reset"
    assert not az.throttled_recently()
