from types import SimpleNamespace

from acapilot.ca_bundle import export_windows_ca_bundle


def test_exports_unique_server_trusted_x509_certificates(tmp_path, monkeypatch):
    monkeypatch.setattr("acapilot.ca_bundle.shutil.which", lambda _name: "powershell.exe")
    monkeypatch.setattr("acapilot.ca_bundle.subprocess.run", lambda *_args, **_kwargs:
                        SimpleNamespace(returncode=0, stdout="cm9vdA==\naXNzdWVy\ncm9vdA==\n", stderr=""))
    path, count = export_windows_ca_bundle(tmp_path / "trusted.pem")
    contents = path.read_text(encoding="ascii")
    assert count == 2
    assert contents.count("BEGIN CERTIFICATE") == 2
    assert "cm9vdA==" in contents and "aXNzdWVy" in contents


def test_no_certificates_fails_without_creating_bundle(tmp_path, monkeypatch):
    monkeypatch.setattr("acapilot.ca_bundle.shutil.which", lambda _name: "powershell.exe")
    monkeypatch.setattr("acapilot.ca_bundle.subprocess.run", lambda *_args, **_kwargs:
                        SimpleNamespace(returncode=0, stdout="", stderr=""))
    try:
        export_windows_ca_bundle(tmp_path / "missing.pem")
    except OSError as exc:
        assert "No certificates" in str(exc)
    else:
        raise AssertionError("export must report an empty Windows certificate store")
    assert not (tmp_path / "missing.pem").exists()
