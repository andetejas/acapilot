import json
import os
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest

from acapilot import audit, governance
from acapilot.cli import main
from acapilot.config import Config, load
from acapilot.doctor import INFO, Doctor, report_text
from acapilot.ui.operations import OperationTracker
from acapilot.ui.restart import OperationFlows, production_warning
from acapilot.util import is_prod


@contextmanager
def local_test_dir():
    path = Path(__file__).resolve().parent / f".governance-test-{uuid.uuid4().hex}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def test_audit_writes_redacted_intent_before_mutation_and_outcome():
    with local_test_dir() as folder:
        path = str(folder / "audit.jsonl")
        resource = "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.App/containerApps/demo"
        secret_value = "never-log-this-token"
        event_id = audit.intent(resource, "edit_environment_variables", ["API_KEY", "safe_name"],
                                actor="operator@example.com", path=path)

        rows = [json.loads(line) for line in open(path, encoding="utf-8")]
        assert rows[0]["phase"] == "intent" and rows[0]["outcome"] == "pending"
        assert rows[0]["actor"] == "operator@example.com"
        assert rows[0]["changed_fields"] == ["API_KEY", "safe_name"]
        assert secret_value not in open(path, encoding="utf-8").read()

        audit.outcome(event_id, resource, "edit_environment_variables", "succeeded",
                      actor="operator@example.com", path=path)
        recent = audit.read(path=path)
        assert [row["outcome"] for row in recent] == ["pending", "succeeded"]
        assert recent[1]["event_id"] == event_id


def test_restart_persists_intent_before_calling_azure():
    with local_test_dir() as folder:
        path = str(folder / "audit.jsonl")
        app_id = "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.App/containerApps/demo"

        class Azure:
            def restart_revision(self, resource, revision):
                events = [json.loads(line) for line in open(path, encoding="utf-8")]
                assert events[-1]["phase"] == "intent"
                assert events[-1]["action"] == "restart"

        class FakeApp:
            az = Azure()
            operations = OperationTracker()

            def audit_intent(self, resource, action, env="", notify=None):
                return audit.intent(resource, action, path=path)

            def audit_outcome(self, event_id, resource, action, result, notify=None):
                audit.outcome(event_id, resource, action, result, path=path)

            def call_from_thread(self, callback, *args, **kwargs):
                return callback(*args, **kwargs)

            def operation_changed(self, *args, **kwargs):
                pass

        class Flow(OperationFlows):
            app = FakeApp()

            def ensure_operation_watch(self, app_id):
                pass

        Flow.app.operations.begin(app_id, "restart", "demo--1")
        OperationFlows._run_restart.__wrapped__(Flow(), app_id, "demo--1", False, "dev")
        rows = [json.loads(line) for line in open(path, encoding="utf-8")]
        assert [row["phase"] for row in rows] == ["intent", "outcome"]
        assert rows[-1]["outcome"] == "succeeded"


def test_audit_records_secret_reads_without_values():
    with local_test_dir() as folder:
        path = str(folder / "audit.jsonl")
        event_id = audit.intent("safe-resource", "secret_read", path=path)
        audit.outcome(event_id, "safe-resource", "secret_read", "succeeded", path=path)
        text = open(path, encoding="utf-8").read()
        assert text.count("secret_read") == 2
        assert "value" not in text


def test_audit_rejects_sensitive_resource_and_only_appends():
    with local_test_dir() as folder:
        path = str(folder / "audit.jsonl")
        audit.intent("token=secret value", "shell", path=path)
        first = open(path, encoding="utf-8").read()
        audit.blocked("safe-resource", "stop", path=path)
        second = open(path, encoding="utf-8").read()
        assert second.startswith(first) and len(second.splitlines()) == 3
        assert "secret" not in second and json.loads(second.splitlines()[0])["resource"] == "redacted"


def test_audit_duration_and_cli(monkeypatch, capsys):
    with local_test_dir() as folder:
        path = str(folder / "audit.jsonl")
        monkeypatch.setenv("ACAPILOT_AUDIT_PATH", path)
        audit.intent("app", "restart")
        with pytest.raises(SystemExit) as result:
            main(["audit", "--since", "7d"])
        assert result.value.code == 0
        assert "restart" in capsys.readouterr().out
    with pytest.raises(ValueError):
        audit.parse_duration("tomorrow")


def test_team_policy_is_monotonic_and_blocks_mutations_on_invalid_file():
    with local_test_dir() as folder:
        path = folder / "team.toml"
        path.write_text('read_only = ["*uat*"]\nallow_shell = false\n[ai]\nenabled = false\n'
                        '[mcp]\nallow = ["trusted-*"]\ndeny = ["trusted-bad"]\n', encoding="utf-8")
        cfg = Config()
        team = governance.load(str(path))
        governance.attach(cfg, team)
        assert governance.denied(cfg, "api-uat", "restart")
        assert governance.denied(cfg, "api-uat", "secret_read")
        assert governance.denied(cfg, "api-dev", "shell")
        assert not governance.denied(cfg, "api-dev", "restart")
        assert not governance.allows_integration(cfg, "ai", "assistant")
        assert governance.allows_integration(cfg, "mcp", "trusted-good")
        assert not governance.allows_integration(cfg, "mcp", "trusted-bad")
        assert governance.requires_shell_confirmation(cfg, "api-prod")
        assert not governance.requires_shell_confirmation(cfg, "api-dev")

        confirmation = folder / "confirmation.toml"
        confirmation.write_text("require_prod_confirmation = true\n", encoding="utf-8")
        governance.attach(cfg, governance.load(str(confirmation)))
        assert governance.requires_shell_confirmation(cfg, "api-dev")

        invalid = folder / "bad.toml"
        invalid.write_text("allow_shell = 'yes'\n", encoding="utf-8")
        governance.attach(cfg, governance.load(str(invalid)))
        assert governance.denied(cfg, "api-dev", "restart")
        assert governance.denied(cfg, "api-dev", "secret_read")   # a broken policy also hides secret values
        assert not governance.denied(cfg, "api-dev", "browse")
        assert not governance.allows_integration(cfg, "mcp", "trusted-good")
        governance.attach(cfg, governance.load(str(folder / "missing.toml")))
        assert governance.denied(cfg, "api-dev", "restart")
        assert not governance.denied(cfg, "api-dev", "browse")


def test_policy_path_from_config_and_environment_override(monkeypatch):
    with local_test_dir() as folder:
        from_config = folder / "from-config.toml"
        from_env = folder / "from-env.toml"
        from_config.write_text("allow_shell = false\n", encoding="utf-8")
        from_env.write_text("allow_shell = true\n", encoding="utf-8")
        settings = folder / "settings.toml"
        settings.write_text(f"team_policy = '{from_config}'\n", encoding="utf-8")
        monkeypatch.delenv("ACAPILOT_TEAM_POLICY", raising=False)
        monkeypatch.delenv("ACAPILOT_POLICY", raising=False)
        cfg = load(str(settings))
        assert cfg.governance.path == str(from_config)
        assert not cfg.governance.allow_shell
        monkeypatch.setenv("ACAPILOT_POLICY", str(from_env))
        cfg = load(str(settings))
        assert cfg.governance.path == str(from_env)
        assert cfg.governance.allow_shell


def test_config_personal_read_only_cannot_be_weakened_by_team():
    with local_test_dir() as folder:
        personal = folder / "personal.toml"
        personal.write_text('read_only = ["*uat*"]\n', encoding="utf-8")
        cfg = load(str(personal))
        governance.attach(cfg, governance.TeamPolicy(configured=True, allow_shell=True))
        assert governance.denied(cfg, "api-uat", "restart")


def test_doctor_displays_policy_source_and_effective_settings_without_contents():
    with local_test_dir() as folder:
        path = folder / "team.toml"
        path.write_text('allow_shell = false\n# marker-secret-should-not-display\n', encoding="utf-8")
        cfg = Config()
        governance.attach(cfg, governance.load(str(path)))
        doctor = Doctor(cfg, which=lambda _: None, run=lambda *a, **k: None, env={}, system="Linux")
        result = doctor.check_team_policy()
        assert result.status == INFO and str(path) in result.detail
        assert "shell = blocked" in result.detail and "marker-secret" not in result.detail
        assert "Team policy" in report_text([result]) and "shell = blocked" in report_text([result])


@pytest.mark.parametrize("env, expected", [
    ("prod", True), ("api-prod-eastus", True), ("prd-canary", True), ("production", True),
    ("nonprod", False), ("product-api", False), ("development", False),
])
def test_production_classification_is_shared_by_warnings_and_write_guard(env, expected):
    assert is_prod(env) is expected
    assert Config().is_read_only(env) is expected
    assert ("PRODUCTION" in production_warning(env)) is expected


def test_audit_log_rotates_and_read_spans_rotated_files(monkeypatch):
    monkeypatch.setattr(audit, "MAX_BYTES", 600)
    monkeypatch.setattr(audit, "KEEP_FILES", 2)
    with local_test_dir() as folder:
        path = str(folder / "audit.jsonl")
        for _ in range(12):
            event_id = audit.intent("safe-resource", "restart", path=path)
            audit.outcome(event_id, "safe-resource", "restart", "succeeded", path=path)
        names = sorted(p.name for p in folder.iterdir())
        assert names == ["audit.jsonl", "audit.jsonl.1", "audit.jsonl.2"]   # older files are dropped
        rows = audit.read(path=path)
        assert rows and len(rows) <= 24
        stamps = [row["timestamp"] for row in rows]
        assert stamps == sorted(stamps)
        assert os.path.getsize(path) < 600 + 400   # the live file stays near the limit


def test_audit_log_below_the_limit_is_not_rotated():
    with local_test_dir() as folder:
        path = str(folder / "audit.jsonl")
        audit.intent("safe-resource", "stop", path=path)
        assert [p.name for p in folder.iterdir()] == ["audit.jsonl"]
