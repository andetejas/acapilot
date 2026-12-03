"""acapilot doctor: each check with fake Azure CLI, Chocolatey and Azure answers."""
import json
from types import SimpleNamespace

from rich.console import Console

from acapilot import __version__, doctor
from acapilot.azure import AzureError
from acapilot.cli import main
from acapilot.config import Config


def fake_run(answers):
    """answers: {'version': (code, stdout), 'account': (code, stdout)}; choco search answers too."""
    def run(cmd, **kw):
        key = cmd[1] if len(cmd) > 1 else ""
        code, out = answers.get(key, (0, ""))
        return SimpleNamespace(returncode=code, stdout=out, stderr=out if code else "")
    return run


AZ_OK = {"version": (0, json.dumps({"azure-cli": "2.64.0", "extensions": {"containerapp": "1.1.0"}})),
         "account": (0, json.dumps({"user": {"name": "you@example.com"}, "name": "DEMO-NONPROD"}))}


class FakeClient:
    def __init__(self, apps=12, fail=None, endpoint="", probe_error=None):
        self.apps, self.fail, self.endpoint, self.probe_error = apps, fail, endpoint, probe_error

    def subscriptions(self):
        if self.fail:
            raise self.fail
        return [{"subscriptionId": "s1", "displayName": "DEMO-NONPROD"}]

    def graph(self, query, subs):
        if query == doctor.GRAPH_LOG_ENDPOINT:
            return [{"endpoint": self.endpoint}] if self.endpoint else []
        return [{"apps": self.apps}]

    def probe_https(self, endpoint):
        assert endpoint == self.endpoint
        if self.probe_error:
            raise self.probe_error


def results(cfg=None, answers=None, client=None, which=None, system="Linux", env=None, tmp_path=None):
    d = doctor.Doctor(cfg or Config(), str(tmp_path / "none.toml") if tmp_path else None,
                      which=which or (lambda name: f"/usr/bin/{name}"), run=fake_run(answers or AZ_OK),
                      make_client=(lambda: client or FakeClient()), env=env or {}, system=system)
    return {c.name: c for c in d.checks()}


def test_everything_in_place(tmp_path):
    r = results(tmp_path=tmp_path)
    assert r["Azure CLI"].status == doctor.PASS and "2.64.0" in r["Azure CLI"].detail
    assert r["Azure sign-in"].status == doctor.PASS and "you@example.com" in r["Azure sign-in"].detail
    assert r["Azure access"].status == doctor.PASS
    assert r["Container apps"].status == doctor.PASS and "12 container apps" in r["Container apps"].detail
    assert r["Config file"].status == doctor.INFO


def test_missing_cli_skips_everything_that_needs_it(tmp_path):
    r = results(which=lambda name: None, tmp_path=tmp_path)
    assert r["Azure CLI"].status == doctor.FAIL and "aka.ms" in r["Azure CLI"].fix
    assert r["Azure sign-in"].status == doctor.SKIP
    assert "Azure access" not in r and "Container apps" not in r


def test_not_signed_in_says_how_to_sign_in(tmp_path):
    answers = dict(AZ_OK, account=(1, "ERROR: Please run 'az login' to setup account."))
    r = results(answers=answers, tmp_path=tmp_path)
    assert r["Azure sign-in"].status == doctor.FAIL and "acapilot --login" in r["Azure sign-in"].fix
    assert r["Azure access"].status == doctor.SKIP


def test_certificate_problem_points_at_the_ca_bundle(tmp_path):
    client = FakeClient(fail=AzureError("Network error: SSLError certificate verify failed"))
    r = results(client=client, tmp_path=tmp_path)
    assert r["Azure access"].status == doctor.FAIL
    assert "system trusted root store" in r["Azure access"].fix and "ca_bundle" in r["Azure access"].fix


def test_doctor_probes_aca_log_host_and_explains_tls_failure(tmp_path):
    ok = results(client=FakeClient(endpoint="https://westeurope.azurecontainerapps.dev"), tmp_path=tmp_path)
    assert ok["ACA log host"].status == doctor.PASS
    failed = results(client=FakeClient(endpoint="https://westeurope.azurecontainerapps.dev",
                                       probe_error=OSError("certificate verify failed")), tmp_path=tmp_path)
    assert failed["ACA log host"].status == doctor.FAIL
    assert "acapilot fix-certs" in failed["ACA log host"].fix


def test_old_cli_no_apps_and_unknown_subscription_filter_are_warnings(tmp_path):
    answers = dict(AZ_OK, version=(0, json.dumps({"azure-cli": "2.40.0", "extensions": {}})))
    r = results(Config(subscriptions=["DEMO-TYPO"]), answers=answers, client=FakeClient(apps=0), tmp_path=tmp_path)
    assert r["Azure CLI"].status == doctor.WARN and "az upgrade" in r["Azure CLI"].fix
    assert r["containerapp extension"].status == doctor.INFO
    assert r["Subscription filter"].status == doctor.WARN and "DEMO-TYPO" in r["Subscription filter"].detail
    assert r["Container apps"].status == doctor.WARN


def test_config_problems_and_missing_ca_bundle(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('refresh = "fast"\n', encoding="utf-8")
    d = doctor.Doctor(Config(ca_bundle=str(tmp_path / "missing.pem")), str(path), which=lambda n: None,
                      run=fake_run({}), env={"HTTPS_PROXY": "http://user:secret@proxy:8080"}, system="Linux")
    r = {c.name: c for c in d.checks()}
    assert r["Config file"].status == doctor.WARN and "whole number" in r["Config file"].detail
    assert r["CA bundle"].status == doctor.FAIL
    assert "secret" not in r["Proxy"].detail
    broken = tmp_path / "broken.toml"
    broken.write_text('update_source = "C:\\packages"\n', encoding="utf-8")   # backslash escape error
    d = doctor.Doctor(Config(), str(broken), which=lambda n: None, run=fake_run({}), env={}, system="Linux")
    r = {c.name: c for c in d.checks()}
    assert r["Config file"].status == doctor.FAIL and "single quotes" in r["Config file"].fix


def test_windows_chocolatey_and_update_folder(tmp_path):
    folder = tmp_path / "packages"
    cfg = Config(update_source="C:\\does\\not\\exist")
    which = {"az": "C:\\az.cmd", "choco": "C:\\choco.exe"}.get
    r = results(cfg, which=which, system="Windows", tmp_path=tmp_path)
    assert r["Chocolatey"].status == doctor.PASS
    assert r["Update source"].status == doctor.WARN   # the app works without its update feed
    assert r["Terminal"].status == doctor.INFO
    folder.mkdir()
    answers = dict(AZ_OK, search=(0, "acapilot|99.0.0\n"))
    r = results(Config(update_source=str(folder)), answers=answers, which=which, system="Windows",
                env={"WT_SESSION": "1"}, tmp_path=tmp_path)
    assert r["Update source"].status == doctor.INFO and "99.0.0" in r["Update source"].detail
    assert r["Terminal"].status == doctor.PASS
    r = results(which=lambda n: "C:\\az.cmd" if n == "az" else None, system="Windows", tmp_path=tmp_path)
    assert r["Chocolatey"].status == doctor.WARN


def test_a_check_that_blows_up_does_not_stop_the_others(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor.Doctor, "check_terminal", lambda self: 1 / 0)
    r = results(system="Windows", which=lambda n: None, tmp_path=tmp_path)
    assert r["terminal"].status == doctor.WARN and "could not check" in r["terminal"].detail


def test_output_and_exit_code(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: None)
    console = Console(record=True, width=120)
    code = doctor.run(Config(), str(tmp_path / "none.toml"), None, console=console)
    text = console.export_text()
    assert code == 1 and "FAIL" in text and "Azure CLI" in text and "1 problem to fix" in text
    assert f"acapilot doctor · {__version__}" in text
    plain = doctor.report_text([doctor.Check("Azure CLI", doctor.FAIL, "missing", "install it")])
    assert "[FAIL] Azure CLI: missing" in plain and "fix: install it" in plain


def test_cli_accepts_doctor_as_a_word(monkeypatch):
    seen = {}
    monkeypatch.setattr("acapilot.cli._doctor", lambda args, cfg: seen.update(mock=args.mock) or 0)
    try:
        main(["doctor", "--mock"])
    except SystemExit as exc:
        assert exc.code == 0
    assert seen == {"mock": True}


class TokenClient(FakeClient):
    def __init__(self, answer="", **kw):
        super().__init__(**kw)
        self.answer, self.asked = answer, []

    def graph(self, query, subs):
        if query == doctor.GRAPH_FIRST_APP:
            return [{"id": "/subscriptions/s1/resourceGroups/rg/providers/Microsoft.App/containerApps/demo"}]
        return super().graph(query, subs)

    def log_token_check(self, app_id):
        self.asked.append(app_id)
        return self.answer


def test_log_stream_token_check_passes(tmp_path):
    client = TokenClient("")
    r = results(client=client, tmp_path=tmp_path)
    assert r["Log stream token"].status == doctor.PASS and client.asked


def test_log_stream_token_check_warns_with_fallback_text(tmp_path):
    r = results(client=TokenClient("409 ErrorGeneratingAuthToken"), tmp_path=tmp_path)
    assert r["Log stream token"].status == doctor.WARN
    assert "falls back to Log Analytics, then the az CLI" in r["Log stream token"].fix


def test_log_stream_token_check_absent_without_method(tmp_path):
    assert "Log stream token" not in results(client=FakeClient(), tmp_path=tmp_path)


def test_tls_fix_text_never_suggests_disabling_verification(tmp_path):
    answers = dict(AZ_OK, account=(1, "SSL: CERTIFICATE_VERIFY_FAILED"))
    r = results(answers=answers, tmp_path=tmp_path)
    fix = r["Azure sign-in"].fix
    assert "acapilot fix-certs" in fix and "verify=False" not in fix and "disable" not in fix.lower().replace(
        "do not turn it off", "")
