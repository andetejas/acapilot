"""Logs through Log Analytics, the 409 log-token retry and the order of the log sources."""
import json
import threading
from types import SimpleNamespace

import pytest

from acapilot import azure as azure_mod
from acapilot import loganalytics as la
from acapilot.azure import AzureClient, AzureError
from acapilot.models import AppInfo

APP_ID = "/subscriptions/s1/resourceGroups/rg-demo/providers/Microsoft.App/containerApps/billing-api"
ENV_ID = "/subscriptions/s1/resourceGroups/rg-demo/providers/Microsoft.App/managedEnvironments/demo-aca-dev"
WS_ID = "/subscriptions/s1/resourceGroups/rg-demo/providers/Microsoft.OperationalInsights/workspaces/demo-ws"
GUID = "11111111-2222-3333-4444-555555555555"
TOKEN_409 = "409 ErrorGeneratingAuthToken: could not generate"


def app_info():
    return AppInfo(id=APP_ID, name="billing-api", env="demo-aca-dev", rg="rg-demo", sub="s1", location="x",
                   prov="Succeeded", running="Running", latest="billing-api--v1", ready="", fqdn="", event_stream="")


def table(columns, rows):
    return {"tables": [{"name": "PrimaryResult", "columns": [{"name": c} for c in columns], "rows": rows}]}


CL_COLS = ["TimeGenerated", "Log_s", "ContainerAppName_s", "RevisionName_s", "ContainerName_s"]


class FakeHttp:
    """Stands in for AzureClient._http: answers Log Analytics POSTs from a script."""

    def __init__(self, answers):
        self.answers, self.posts = list(answers), []

    def post(self, url, headers=None, json=None, timeout=None):
        self.posts.append((url, json["query"], headers))
        status, body = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return SimpleNamespace(status_code=status, text=__import__("json").dumps(body), json=lambda: body)


def missing_table():
    return 400, {"error": {"code": "BadArgumentError", "message": "Failed to resolve table or column expression"}}


def client(answers=(), env=None, mode="auto"):
    az = AzureClient.__new__(AzureClient)
    az.log_mode, az._lock, az.calls = mode, threading.Lock(), 0
    az.LA_POLL_SECONDS = 0.01
    az.LOG_TOKEN_RETRY_SECONDS = 0
    az._http = FakeHttp(answers)
    az._cred = SimpleNamespace(get_token=lambda scope: SimpleNamespace(token="la-token", expires_on=2**40))
    arm = []
    env = env or {"properties": {"appLogsConfiguration": {"destination": "log-analytics",
                                                         "logAnalyticsConfiguration": {"customerId": GUID}}}}

    def call(method, url, **kw):
        arm.append((method, url))
        if "getAuthToken" in url:
            return SimpleNamespace(json=lambda: {"properties": {"token": "rest-token"}})
        if url.startswith(f"{azure_mod.ARM}{APP_ID}?"):
            return SimpleNamespace(json=lambda: {"properties": {"managedEnvironmentId": ENV_ID}})
        if "diagnosticSettings" in url:
            return SimpleNamespace(json=lambda: {"value": [{"properties": {"workspaceId": WS_ID}}]})
        if url.startswith(f"{azure_mod.ARM}{WS_ID}"):
            return SimpleNamespace(json=lambda: {"properties": {"customerId": GUID}})
        return SimpleNamespace(json=lambda: env)
    az._call = call
    az.arm = arm
    return az


def no_rest(monkeypatch):
    def refuse(*a, **kw):
        raise AzureError("rest down")
    monkeypatch.setattr(AzureClient, "_open_rest_stream", staticmethod(refuse))


# ---- pure parts -------------------------------------------------------------------------------------------------
def test_kql_for_console_logs_filters_app_revision_replica_container():
    kql = la.build_query("console", "cl", "billing-api", "billing-api--v1", "r1", "api", 150)
    assert kql.splitlines()[0] == "ContainerAppConsoleLogs_CL"
    assert "TimeGenerated > ago(1h)" in kql and "ContainerAppName_s =~ 'billing-api'" in kql
    assert "RevisionName_s == 'billing-api--v1'" in kql and "ContainerGroupName_s == 'r1'" in kql
    assert "ContainerName_s == 'api'" in kql and kql.endswith("| take 150\n| order by TimeGenerated asc")


def test_kql_for_the_other_table_form_and_for_follow_up_reads():
    kql = la.build_query("system", "std", "billing-api", tail=50, since="2026-10-15T10:00:00.5Z")
    assert kql.splitlines()[0] == "ContainerAppSystemLogs" and "ContainerAppName =~" in kql
    assert "TimeGenerated >= datetime(2026-10-15T10:00:00.5Z)" in kql and "ago(1h)" not in kql
    assert "| order by TimeGenerated asc\n| take 50" in kql and "ContainerName" not in kql


def test_kql_quotes_in_names_cannot_break_out():
    kql = la.build_query("console", "cl", "a' or 1==1 //", tail=5)
    assert "=~ 'a\\' or 1==1 //'" in kql


def test_response_is_parsed_and_custom_suffixes_removed():
    rows = la.parse_response(table(CL_COLS, [["2026-10-15T10:00:00Z", "hello", "billing-api", "v1", "api"]]))
    assert rows == [{"TimeGenerated": "2026-10-15T10:00:00Z", "Log": "hello", "ContainerAppName": "billing-api",
                     "RevisionName": "v1", "ContainerName": "api"}]
    assert la.parse_response({}) == [] and la.parse_response({"tables": []}) == []


def test_lines_have_the_same_shape_as_the_rest_stream():
    row = {"TimeGenerated": "2026-10-15T10:00:00Z", "Log": "boot", "Type": "Warning", "Reason": "ProbeFailed"}
    console = json.loads(la.console_line(row))
    assert console["TimeStamp"] == "2026-10-15T10:00:00Z" and console["Log"] == "boot"
    system = json.loads(la.system_line(row))
    assert system["Msg"] == "boot" and system["Reason"] == "ProbeFailed" and system["Type"] == "Warning"


def test_workspace_destinations():
    cfg = {"properties": {"appLogsConfiguration": {"destination": "log-analytics",
                                                  "logAnalyticsConfiguration": {"customerId": GUID}}}}
    assert la.workspace_from_environment(cfg) == ("log-analytics", GUID)
    assert la.workspace_from_environment({"properties": {"appLogsConfiguration": {
        "destination": "azure-monitor"}}}) == ("azure-monitor", "")
    assert la.workspace_from_environment({}) == ("", "")


def test_dedupe_drops_rows_seen_at_the_boundary_timestamp():
    d = la.Dedupe()
    a = {"TimeGenerated": "2026-10-15T10:00:00Z", "Log": "a"}
    b = {"TimeGenerated": "2026-10-15T10:00:00Z", "Log": "b"}
    c = {"TimeGenerated": "2026-10-15T10:00:01Z", "Log": "c"}
    assert d.fresh([a]) == [a] and d.fresh([a, b, c]) == [b, c] and d.fresh([b, c]) == []
    assert d.last == "2026-10-15T10:00:01Z"


# ---- workspace lookup ----------------------------------------------------------------------------------------------
def test_workspace_from_environment_and_from_diagnostic_settings():
    az = client()
    assert az._la_workspace(app_info()) == GUID
    monitor = client(env={"properties": {"appLogsConfiguration": {"destination": "azure-monitor"}}})
    assert monitor._la_workspace(app_info()) == GUID
    urls = [u for _, u in monitor.arm]
    assert any(f"{ENV_ID}/providers/Microsoft.Insights/diagnosticSettings?api-version=2021-05-01-preview" in u
               for u in urls)


def test_no_workspace_gives_a_plain_message():
    az = client(env={"properties": {}})
    with pytest.raises(AzureError, match="does not send logs to a Log Analytics workspace"):
        az._la_workspace(app_info())


# ---- querying, table fallback, polling ---------------------------------------------------------------------------
def test_query_uses_our_own_session_with_the_log_analytics_token():
    az = client([(200, table(CL_COLS, []))])
    az._la_rows(GUID, "console", app_info(), "", "", "", 10)
    url, kql, headers = az._http.posts[0]
    assert url == f"https://api.loganalytics.io/v1/workspaces/{GUID}/query"
    assert kql.startswith("ContainerAppConsoleLogs_CL")
    assert headers == {"Authorization": "Bearer la-token"}


def test_table_form_falls_back_when_the_cl_table_is_missing_and_is_remembered():
    ok = (200, table(["TimeGenerated", "Log"], [["2026-10-15T10:00:00Z", "x"]]))
    az = client([missing_table(), ok, ok])
    assert az._la_rows(GUID, "console", app_info(), "", "", "", 10)[0]["Log"] == "x"
    assert [p[1].splitlines()[0] for p in az._http.posts] == ["ContainerAppConsoleLogs_CL", "ContainerAppConsoleLogs"]
    az._la_rows(GUID, "console", app_info(), "", "", "", 10)
    assert az._http.posts[-1][1].startswith("ContainerAppConsoleLogs\n")      # no more _CL attempt


def test_both_tables_missing_is_explained():
    az = client([missing_table()])
    with pytest.raises(AzureError, match="no Container Apps log table"):
        az._la_rows(GUID, "console", app_info(), "", "", "", 10)


def test_missing_role_is_explained():
    az = client([(403, {"error": {"code": "InsufficientAccessError"}})])
    with pytest.raises(AzureError, match="Log Analytics Reader"):
        az._la_rows(GUID, "console", app_info(), "", "", "", 10)


def test_tls_failure_is_reported_with_the_known_wording():
    az = client()

    def boom(*a, **kw):
        raise azure_mod.requests.exceptions.SSLError("bad cert")
    az._http.post = boom
    with pytest.raises(AzureError, match="TLS certificate verification failed"):
        az._la_rows(GUID, "console", app_info(), "", "", "", 10)


def test_stream_polls_for_new_rows_without_repeats():
    r1 = ["2026-10-15T10:00:00Z", "one", "billing-api", "v1", "api"]
    r2 = ["2026-10-15T10:00:05Z", "two", "billing-api", "v1", "api"]
    az = client([(200, table(CL_COLS, [r1])), (200, table(CL_COLS, [r1, r2])), (200, table(CL_COLS, [r2]))])
    iterator, close = az._la_stream("console", app_info(), "", "", "", 100, lambda m: None)
    got = [json.loads(next(iterator))["Log"] for _ in range(2)]
    close()
    assert got == ["one", "two"]
    assert "TimeGenerated >= datetime(2026-10-15T10:00:00Z)" in az._http.posts[1][1]


def test_stream_with_no_rows_is_not_an_error_but_says_so():
    az = client([(200, table(CL_COLS, []))])
    seen = []
    iterator, close = az._la_stream("console", app_info(), "", "", "", 100, seen.append)
    close()
    assert seen == [la.NO_ROWS] and list(iterator) == []


# ---- the 409 log token -----------------------------------------------------------------------------------------------
def token_client(outcomes):
    az = AzureClient.__new__(AzureClient)
    az.LOG_TOKEN_RETRY_SECONDS = 0
    calls = []

    def call(method, url, **kw):
        calls.append(url)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(json=lambda: {"properties": {"token": outcome}})
    az._call = call
    return az, calls


def test_409_is_retried_once_then_works():
    az, calls = token_client([AzureError(TOKEN_409), "tok"])
    assert az._log_token(APP_ID) == "tok" and len(calls) == 2


def test_second_409_gives_the_plain_explanation():
    az, calls = token_client([AzureError(TOKEN_409), AzureError(TOKEN_409)])
    with pytest.raises(AzureError) as err:
        az._log_token(APP_ID)
    assert "409 ErrorGeneratingAuthToken" in str(err.value) and "trying Log Analytics next" in str(err.value)
    assert len(calls) == 2


def test_other_errors_are_not_retried():
    az, calls = token_client([AzureError("403 Forbidden")])
    with pytest.raises(AzureError, match="403"):
        az._log_token(APP_ID)
    assert len(calls) == 1


def test_token_is_cached_per_app_and_check_never_returns_it():
    az, calls = token_client(["tok", "tok2"])
    assert az._log_token(APP_ID) == az._log_token(APP_ID) == "tok" and len(calls) == 1
    assert az._log_token(APP_ID + "2") == "tok2"
    assert az.log_token_check(APP_ID) == ""
    failing, _ = token_client([AzureError(TOKEN_409), AzureError(TOKEN_409)])
    text = failing.log_token_check(APP_ID)
    assert "ErrorGeneratingAuthToken" in text and "tok" not in text.replace("token", "")


# ---- order of the sources -------------------------------------------------------------------------
def az_cli_spy(monkeypatch, fail=False):
    calls = []

    def fake(self, *a, **kw):
        calls.append(a)
        if fail:
            raise AzureError("no az")
        return iter(["az-line"]), lambda: None
    monkeypatch.setattr(AzureClient, "_az_stream", fake)
    return calls


def test_rest_fails_then_log_analytics_is_used_and_az_is_not_called(monkeypatch):
    no_rest(monkeypatch)
    spy = az_cli_spy(monkeypatch)
    az = client([(200, table(CL_COLS, [["2026-10-15T10:00:00Z", "hi", "billing-api", "v1", "api"]]))])
    lines, close, label = az.log_stream(app_info(), "v1", "r1", "api")
    first = json.loads(next(lines))["Log"]
    close()
    assert label == "Log Analytics, ~2-5 min delay" == la.LABEL and first == "hi"
    assert not spy


def test_system_events_use_the_same_label(monkeypatch):
    no_rest(monkeypatch)
    spy = az_cli_spy(monkeypatch)
    az = client([(200, table(["TimeGenerated", "Log_s", "Reason_s", "Type_s"],
                             [["2026-10-15T10:00:00Z", "Probe failed", "ProbeFailed", "Warning"]]))])
    lines, close, label = az.system_stream(app_info())
    first = json.loads(next(lines))
    close()
    assert label == la.LABEL and first["Reason"] == "ProbeFailed" and not spy


def test_log_analytics_fails_then_az_is_called(monkeypatch):
    no_rest(monkeypatch)
    spy = az_cli_spy(monkeypatch)
    az = client([(403, {})])
    messages = []
    lines, close, label = az.log_stream(app_info(), "v1", "r1", "api", on_status=messages.append)
    assert label == "az CLI" and spy and any("Log Reader" in m or "Log Analytics Reader" in m for m in messages)


def test_409_then_log_analytics_makes_logs_work(monkeypatch):
    spy = az_cli_spy(monkeypatch)
    az = client([(200, table(CL_COLS, [["2026-10-15T10:00:00Z", "ok", "billing-api", "v1", "api"]]))])
    base = az._call

    def call(method, url, **kw):
        if "getAuthToken" in url:
            raise AzureError(TOKEN_409)
        return base(method, url, **kw)
    az._call = call
    lines, close, label = az.log_stream(app_info(), "v1", "r1", "api")
    close()
    assert label == la.LABEL and not spy


def test_la_mode_skips_rest_and_az(monkeypatch):
    spy = az_cli_spy(monkeypatch)
    az = client([(200, table(CL_COLS, []))], mode="la")
    lines, close, label = az.log_stream(app_info(), "v1", "r1", "api")
    close()
    assert label == la.LABEL and not spy and not any("getAuthToken" in u for _, u in az.arm)


def test_all_sources_failing_keeps_the_tls_message(monkeypatch):
    no_rest(monkeypatch)
    az_cli_spy(monkeypatch, fail=True)
    az = client([(403, {})])
    with pytest.raises(AzureError) as err:
        az.log_stream(app_info(), "v1", "r1", "api")
    assert "Log Analytics Reader" in str(err.value) and "no az" in str(err.value)


def test_recent_logs_and_tails_fall_back_to_log_analytics(monkeypatch):
    no_rest(monkeypatch)
    monkeypatch.setattr(AzureClient, "_az_recent", staticmethod(lambda *a, **kw: pytest.fail("az used")))
    row = ["2026-10-15T10:00:00Z", "line", "billing-api", "v1", "api"]
    az = client([(200, table(CL_COLS, [row]))])
    assert [json.loads(x)["Log"] for x in az.recent_logs(app_info(), "console", "v1", "r1", "api")] == ["line"]
    lines, errors = az.log_tails(app_info(), [("v1", "r1", "api", "https://x/logstream")])
    assert errors == {} and json.loads(lines[("v1", "r1", "api")][0])["Log"] == "line"
