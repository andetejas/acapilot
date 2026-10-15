"""One shared secret vocabulary for crash logs, doctor output and environment compare."""
import pytest

from acapilot import compare, crash, masking


@pytest.mark.parametrize("text", [
    "Authorization: Bearer eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl",
    "DefaultEndpointsProtocol=https;AccountName=x;AccountKey=abc123secret==;EndpointSuffix=core.windows.net",
    "Endpoint=sb://x.servicebus.windows.net/;SharedAccessKeyName=r;SharedAccessKey=abc123secret=",
    "https://x.blob.core.windows.net/c?sv=2022&sig=abc123secret%3D",
    "Server=db;User Id=app;Password=abc123secret;",
    'response {"accessToken": "abc123secret", "expiresOn": 1}',
    "client_secret=abc123secret&grant_type=client_credentials",
    "api-key: abc123secret",
    "-----BEGIN RSA PRIVATE KEY-----\nabc123secret\n-----END RSA PRIVATE KEY-----",
])
def test_redact_masks_every_known_secret_shape(text):
    assert "abc123secret" not in masking.redact(text)


def test_redact_keeps_ordinary_text():
    text = "image acr.azurecr.io/api@sha256:0123abcd revision api--0000123 signal=ok design-mode on"
    assert masking.redact(text) == text


@pytest.mark.parametrize("name, value, secret", [
    ("DB_PASSWORD", "x", True), ("STORAGE_CONNECTION_STRING", "x", True), ("API_KEY", "x", True),
    ("SAS_URL", "x", True), ("CLIENT_SECRET", "x", True),
    ("ANY", "AccountKey=abc==", True), ("ANY", "eyJhbGciOiJSUzI1NiJ9.eyJzdWIi.sig", True),
    ("SIGNAL_LEVEL", "3", False), ("DESIGN_MODE", "dark", False), ("PWD", "/app", False),
    ("PROFILE", "dev", False), ("PRICING_URL", "https://pricing-dev.example.com", False),
])
def test_looks_secret(name, value, secret):
    assert masking.looks_secret(name, value) is secret


def test_crash_and_compare_use_the_shared_rules():
    assert crash.redact is masking.redact
    assert compare.looks_secret is masking.looks_secret


def test_diagnosis_evidence_and_copied_report_are_masked():
    from datetime import datetime, timezone

    from acapilot import evidence as ev
    from acapilot.diagnose import analyze, report_text
    from acapilot.models import AppInfo
    app = AppInfo("/subscriptions/s/resourceGroups/rg/providers/Microsoft.App/containerApps/a", "a", "dev", "rg",
                  "s", "westeurope", "Succeeded", "Running", "a--1", "a--1", "", "")
    app.status = "UNHEALTHY"
    line = ev.LogLine(datetime(2026, 10, 1, tzinfo=timezone.utc),
                      "ERROR cannot connect: Server=db;User Id=app;Password=abc123secret; timed out", "r1")
    window = ev.window_of([line])
    findings = analyze(app, {}, [], {}, system_lines=['{"Reason": "Failed", "Msg": "sig=abc123secret failed"}'],
                       log_window=window, error_groups=ev.group_errors([line], window))
    text = report_text(app, findings)
    assert "abc123secret" not in text and "Password=***" in text
