"""acapilot fix-certs: fake exporter and fake HTTPS probe, so no network and no PowerShell."""
import re
from pathlib import Path

from acapilot import ca_bundle
from acapilot import config as config_mod
from acapilot.ca_bundle import fix_certs
from acapilot.cli import main


def exporter_to(tmp_path, count=3):
    def export(output=None):
        path = Path(output) if output else tmp_path / "ca-bundle.pem"
        path.write_text("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n")
        return path, count
    return export


def run(tmp_path, cfg, prober=lambda url, bundle: None, **kw):
    lines = []
    kw.setdefault("system", "Windows")
    kw.setdefault("exporter", exporter_to(tmp_path))
    code = fix_certs(config_path=str(cfg), prober=prober, out=lines.append, **kw)
    return code, "\n".join(lines)


def test_success_writes_ca_bundle_and_explains(tmp_path):
    cfg = tmp_path / "config.toml"
    seen = []
    code, text = run(tmp_path, cfg, prober=lambda url, bundle: seen.append((url, bundle)))
    assert code == 0
    assert config_mod.read_raw(str(cfg))[1]["ca_bundle"] == str(tmp_path / "ca-bundle.pem")
    assert {b is None for _, b in seen} == {True, False}   # tested with the bundle and with the OS store
    assert all(u == "https://management.azure.com/" for u, _ in seen)
    assert "verification stays ON" in text and "To undo" in text and "ca-bundle.pem" in text


def test_existing_keys_and_tables_are_kept(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("refresh = 45\n\n[theme]\nlabel = '#fff'\n")
    assert run(tmp_path, cfg)[0] == 0
    data = config_mod.read_raw(str(cfg))[1]
    assert data["refresh"] == 45 and data["theme"] == {"label": "#fff"} and "ca_bundle" in data


def test_check_changes_nothing(tmp_path):
    cfg = tmp_path / "config.toml"
    called = []
    code, text = run(tmp_path, cfg, check_only=True, output=str(tmp_path / "x.pem"),
                     exporter=lambda *a: called.append(1))
    assert not called and not cfg.exists() and not (tmp_path / "x.pem").exists()
    assert code == 1 and "nothing is exported" in text


def test_check_passes_with_existing_bundle(tmp_path):
    pem = tmp_path / "x.pem"
    pem.write_text("x")
    code, _ = run(tmp_path, tmp_path / "c.toml", check_only=True, output=str(pem))
    assert code == 0 and not (tmp_path / "c.toml").exists()


def test_failure_gives_advice_and_leaves_config(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("refresh = 45\n")

    def prober(url, bundle):
        raise OSError("certificate verify failed")
    code, text = run(tmp_path, cfg, prober=prober)
    assert code == 1 and cfg.read_text() == "refresh = 45\n"
    assert "NOT changed" in text and "PEM" in text and "stays ON" in text


def test_export_failure_changes_nothing(tmp_path):
    cfg = tmp_path / "config.toml"

    def boom(output=None):
        raise OSError("no PowerShell")
    code, text = run(tmp_path, cfg, exporter=boom)
    assert code == 1 and not cfg.exists() and "Nothing was changed" in text


def test_non_windows_message(tmp_path):
    code, text = run(tmp_path, tmp_path / "c.toml", system="Linux")
    assert code == 0 and "already uses the operating system" in text and "ca_bundle" in text
    assert not (tmp_path / "c.toml").exists()


def test_cli_dispatch(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("acapilot.ca_bundle.platform", None, raising=False)
    try:
        main(["fix-certs", "--check", "--config", str(tmp_path / "c.toml")])
    except SystemExit as exc:
        assert exc.code in (0, 1)
    assert capsys.readouterr().out


def test_no_code_path_disables_tls_verification():
    root = Path(__file__).resolve().parents[1] / "src"
    forbidden = [r"verify\s*=\s*False", "AZURE_CLI_DISABLE_CONNECTION_VERIFICATION", "PYTHONHTTPSVERIFY",
                 r"CURL_CA_BUNDLE\s*[\"']\]?\s*=\s*[\"']{2}", "_create_unverified_context", "CERT_NONE"]
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for pattern in forbidden:
            assert not re.search(pattern, text), f"{path} contains {pattern}"


def test_private_ca_detection_handles_garbage(tmp_path):
    pem = tmp_path / "x.pem"
    pem.write_text("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n")
    assert ca_bundle.private_ca_subjects(pem) is None


def _client(bundle=None):
    from acapilot.azure import AzureClient
    az = AzureClient.__new__(AzureClient)
    az.ca_bundle = bundle
    return az


def test_az_environment_uses_configured_bundle(monkeypatch):
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("ACAPILOT_CA_BUNDLE", raising=False)
    assert _client("C:\\ca.pem")._az_environment()["REQUESTS_CA_BUNDLE"] == "C:\\ca.pem"


def test_az_environment_falls_back_to_exported_bundle(tmp_path, monkeypatch):
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("ACAPILOT_CA_BUNDLE", raising=False)
    missing = tmp_path / "none.pem"
    monkeypatch.setattr(ca_bundle, "DEFAULT_PATH", missing)
    assert "REQUESTS_CA_BUNDLE" not in _client()._az_environment()
    missing.write_text("x")
    env = _client()._az_environment()
    assert env["REQUESTS_CA_BUNDLE"] == str(missing)
    assert not any("VERIFICATION" in k or "HTTPSVERIFY" in k for k in env)
