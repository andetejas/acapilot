"""Diagnosis: classification rules, findings from Azure data, recent-log fetching and the screen."""
import asyncio
import json
from types import SimpleNamespace

from test_ui import wait_until
from textual.widgets import DataTable

from acapilot import azure as azure_mod
from acapilot.azure import AzureClient
from acapilot.config import AIConfig, Config
from acapilot.diagnose import CRITICAL, INFO, OK, WARNING, analyze, classify, parse_event, report_text
from acapilot.mock import MockAzure
from acapilot.models import AppInfo
from acapilot.ui.app import Acapilot
from acapilot.ui.diagnose import DiagnoseScreen, error_lines
from acapilot.ui.logs import LogScreen


def app_info(status="UP", latest="app--v2", ready="app--v2", prov="Succeeded"):
    a = AppInfo("/subscriptions/s/resourceGroups/rg/providers/Microsoft.App/containerApps/app", "app", "dev",
                "rg", "s", "westeurope", prov, "Running", latest, ready, "app.example", "")
    a.status = status
    return a


def rev(name, active=True, **props):
    base = {"active": active, "replicas": 1 if active else 0, "healthState": "Healthy", "runningState": "Running",
            "template": {"containers": [{"name": "app", "resources": {"cpu": 0.5, "memory": "1Gi"}}],
                         "scale": {"minReplicas": 1}}}
    base.update(props)
    return {"name": name, "properties": base}


def replica(name, **container):
    c = {"name": "app", "ready": True, "restartCount": 0, "runningState": "Running"}
    c.update(container)
    return {"name": name, "properties": {"containers": [c]}}


APP_JSON = {"properties": {"configuration": {
    "ingress": {"targetPort": 8080},
    "registries": [{"server": "myacr.azurecr.io", "identity": "id-app"}]}}}


def titles(findings):
    return [f.title for f in findings]


def test_classify_known_failure_messages():
    cases = {
        "Failed to pull image 'x:1': manifest unknown": "image",
        "Container terminated with exit code '137' (OOMKilled)": "memory",
        "java.lang.OutOfMemoryError: Java heap space": "memory",
        "unable to fetch secret 'db' from Key Vault: Forbidden": "secret",
        "dial tcp 10.0.0.5:8080: connect: connection refused": "port",
        "Probe of Readiness failed with status code: 503": "probe",
        "Back-off restarting failed container": "crash",
        "Container exited with code 1": "crash",
        "Insufficient cpu to schedule replica": "capacity",
    }
    for text, key in cases.items():
        assert classify(text).key == key, text
    assert classify("GET /health 200 in 3ms") is None


def test_parse_event_reads_the_stream_json():
    line = json.dumps({"Type": "Warning", "Reason": "ProbeFailed", "Msg": "Probe of StartUp failed",
                       "ReplicaName": "r1"})
    assert parse_event(line) == ("ProbeFailed: Probe of StartUp failed  [r1]", "Warning")
    assert parse_event("plain text") == ("plain text", "")


def test_image_pull_failure_names_the_registry():
    findings = analyze(app_info("FAILED", prov="Failed"), APP_JSON, [rev("app--v2")], {"app--v2": []},
                       system_lines=[json.dumps({"Type": "Warning", "Reason": "ImagePullFailure",
                                                 "Msg": "Failed to pull image 'myacr.azurecr.io/app:9'"})])
    assert findings[0].severity == CRITICAL
    image = next(f for f in findings if f.category == "image")
    assert any("myacr.azurecr.io" in h and "AcrPull" in h for h in image.hints)
    assert "The last deployment failed" in titles(findings)


def test_out_of_memory_shows_current_memory_and_points_at_the_replica():
    findings = analyze(app_info("UNHEALTHY"), APP_JSON, [rev("app--v2", healthState="Unhealthy")],
                       {"app--v2": [replica("r1", restartCount=5, runningStateDetails="OOMKilled")]})
    memory = next(f for f in findings if f.category == "memory")
    assert memory.severity == CRITICAL and "1Gi" in memory.hints[0]
    assert memory.target == ("app--v2", "r1", "app")
    restarts = next(f for f in findings if f.category == "restarts")
    assert restarts.severity == CRITICAL and "5 times" in restarts.title


def test_revision_that_never_became_ready_is_explained():
    revisions = [rev("app--v1"), rev("app--v2", active=False, runningState="Failed",
                                     runningStateDetails="The TargetPort 8080 does not match the listening port")]
    findings = analyze(app_info("REV-FAIL", latest="app--v2", ready="app--v1"), APP_JSON, revisions,
                       {"app--v1": [replica("r1")], "app--v2": []})
    assert findings[0].title == "The newest revision app--v2 never became ready"
    port = next(f for f in findings if f.category == "port")
    assert any("app--v2" in e for e in port.evidence)


def test_probe_on_a_different_port_than_ingress_is_flagged():
    r = rev("app--v2")
    r["properties"]["template"]["containers"][0]["probes"] = [{"type": "Liveness", "httpGet": {"port": 9090}}]
    findings = analyze(app_info(), APP_JSON, [r], {"app--v2": [replica("r1")]})
    mismatch = next(f for f in findings if f.category == "probe-port")
    assert mismatch.severity == WARNING and "9090" in mismatch.detail and "8080" in mismatch.detail


def test_healthy_app_says_so_and_idle_is_explained():
    healthy = analyze(app_info(), APP_JSON, [rev("app--v2")], {"app--v2": [replica("r1", restartCount=1)]})
    assert healthy[0].severity == OK or all(f.severity in (INFO, OK) for f in healthy)
    assert "No problems found" in titles(healthy)
    r = rev("app--v2", replicas=0)
    r["properties"]["template"]["scale"] = {"minReplicas": 0}
    idle = app_info("IDLE")
    idle.revisions = [r]
    assert "Scaled to zero" in titles(analyze(idle, APP_JSON, [r], {"app--v2": []}))


def test_read_errors_are_reported_not_raised():
    findings = analyze(app_info(), {}, [], {}, errors=["revisions: 403 AuthorizationFailed"])
    assert findings[0].severity == WARNING and "403" in findings[0].detail
    assert "[WARNING] Some data could not be read" in report_text(app_info(), findings)


def test_error_lines_keeps_only_errors():
    lines = [json.dumps({"TimeStamp": "2026-09-21T08:00:00Z", "Log": m})
             for m in ("INFO started", "ERROR db timeout", "batch finished with 0 errors")]
    assert [x.split(" ", 2)[2] for x in error_lines(lines)] == ["ERROR db timeout"]


def test_recent_logs_asks_rest_not_to_follow(monkeypatch):
    az = AzureClient.__new__(AzureClient)
    az.log_mode, az._http = "auto", None
    az._call = lambda method, url, **kw: SimpleNamespace(json=lambda: {"properties": {
        "token": "t", "eventStreamEndpoint": "https://x.azurecontainerapps.dev/subscriptions/s/eventstream"}})
    seen = {}

    def fake_open(session, url, token, container, tail, fmt):
        seen["url"] = url
        return iter(["a", "b"]), lambda: None
    monkeypatch.setattr(AzureClient, "_open_rest_stream", staticmethod(fake_open))
    a = app_info()
    assert az.recent_logs(a, "system") == ["a", "b"]
    assert seen["url"].endswith("/eventstream?follow=false")


def test_recent_logs_falls_back_to_az_cli(monkeypatch):
    az = AzureClient.__new__(AzureClient)
    az.log_mode = "az"
    calls = []
    monkeypatch.setattr(azure_mod.shutil, "which", lambda name: "az")
    monkeypatch.setattr(azure_mod.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(
        returncode=0, stdout='{"Msg": "x"}\n\n{"Msg": "y"}\n', stderr=""))
    assert az.recent_logs(app_info(), "console", "app--v2", "r1", "app", tail=50) == ['{"Msg": "x"}', '{"Msg": "y"}']
    cmd = calls[0]
    assert cmd[cmd.index("--follow") + 1] == "false" and cmd[cmd.index("--type") + 1] == "console"
    assert cmd[cmd.index("--replica") + 1] == "r1"


def test_w_opens_the_diagnosis_and_l_opens_the_culprits_logs():
    async def scenario():
        app = Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 40)) as pilot:
            def unhealthy_row():
                table = app.screen.query_one("#apps", DataTable)
                return next((i for i in range(table.row_count)
                             if str(table.get_row_at(i)[0]).endswith("UNHEALTHY")), None)
            assert await wait_until(pilot, lambda: unhealthy_row() is not None), "apps never loaded"
            table = app.screen.query_one("#apps", DataTable)
            row = next(i for i in range(table.row_count) if str(table.get_row_at(i)[0]).endswith("UNHEALTHY"))
            table.move_cursor(row=row)
            await pilot.press("w")
            assert await wait_until(pilot, lambda: isinstance(app.screen, DiagnoseScreen) and app.screen.findings), \
                "diagnosis never finished"
            screen = app.screen
            assert isinstance(screen, DiagnoseScreen)
            assert screen.findings and screen.findings[0].severity == CRITICAL
            assert any(f.category == "memory" for f in screen.findings)
            await pilot.press("y")
            assert await wait_until(pilot, lambda: any("diagnosis report" in n.text for n in app.notification_history))
            assert any("diagnosis report" in n.text for n in app.notification_history)
            await pilot.press("l")
            assert await wait_until(pilot, lambda: isinstance(app.screen, LogScreen))
            assert isinstance(app.screen, LogScreen)
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: isinstance(app.screen, DiagnoseScreen))
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "AppsScreen")
            assert type(app.screen).__name__ == "AppsScreen"
    asyncio.run(scenario())


def test_ai_explanation_requires_opt_in_and_confirmation(monkeypatch):
    from acapilot.ai import Diagnosis

    class FakeProvider:
        def diagnose(self, evidence):
            assert evidence["service"] and "app_json" not in evidence
            return Diagnosis("Requests fail", "startup", "Registry authentication", "medium",
                             next_checks=["Check the pull identity"])

    monkeypatch.setattr("acapilot.ui.diagnose.ai_mod.create_provider", lambda _config: FakeProvider())

    async def scenario():
        cfg = Config(ai=AIConfig(enabled=True))
        app = Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=cfg)
        async with app.run_test(size=(160, 40)) as pilot:
            table = app.screen.query_one("#apps", DataTable)

            def unhealthy():
                return next((i for i in range(table.row_count)
                             if str(table.get_row_at(i)[0]).endswith("UNHEALTHY")), None)
            assert await wait_until(pilot, lambda: unhealthy() is not None)
            table.move_cursor(row=unhealthy())
            await pilot.press("w")
            assert await wait_until(pilot, lambda: isinstance(app.screen, DiagnoseScreen))
            assert await wait_until(pilot, lambda: bool(app.screen.findings) and bool(app.screen._base))
            await pilot.press("A")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "ConfirmScreen")
            await pilot.press("y")
            assert await wait_until(pilot, lambda: getattr(app.screen, "ai_result", None) is not None)
            assert app.screen.ai_result.probable_cause == "Registry authentication"
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: type(app.screen).__name__ == "AppsScreen")
    asyncio.run(scenario())


def test_team_policy_can_block_ai_even_when_the_user_enabled_it():
    from acapilot.governance import TeamPolicy

    async def scenario():
        cfg = Config(ai=AIConfig(enabled=True))
        cfg.governance = TeamPolicy(configured=True, ai_enabled=False)
        app = Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=cfg)
        async with app.run_test(size=(160, 40)) as pilot:
            table = app.screen.query_one("#apps", DataTable)

            def unhealthy():
                return next((i for i in range(table.row_count)
                             if str(table.get_row_at(i)[0]).endswith("UNHEALTHY")), None)
            assert await wait_until(pilot, lambda: unhealthy() is not None)
            table.move_cursor(row=unhealthy())
            await pilot.press("w")
            assert await wait_until(pilot, lambda: isinstance(app.screen, DiagnoseScreen))
            assert await wait_until(pilot, lambda: bool(app.screen.findings) and bool(app.screen._base))
            await pilot.press("A")
            assert await wait_until(pilot, lambda: any("blocked by team policy" in n.text
                                                        for n in app.notification_history))
            assert type(app.screen).__name__ == "DiagnoseScreen"   # no confirmation dialog opened
    asyncio.run(scenario())


def test_a_log_line_alone_is_a_warning_until_azure_confirms_it():
    alone = analyze(app_info(), APP_JSON, [rev("app--v2")], {"app--v2": [replica("r1")]},
                    console_lines=["java.lang.OutOfMemoryError: Java heap space"])
    assert next(f for f in alone if f.category == "memory").severity == WARNING
    confirmed = analyze(app_info("UNHEALTHY"), APP_JSON, [rev("app--v2")],
                        {"app--v2": [replica("r1", runningStateDetails="OOMKilled")]},
                        console_lines=["java.lang.OutOfMemoryError: Java heap space"])
    memory = next(f for f in confirmed if f.category == "memory")
    assert memory.severity == CRITICAL and len(memory.evidence) == 2
