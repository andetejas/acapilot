"""Command-line dispatch and the terminal helpers (clipboard, new terminal tab), without real processes."""
import sys
from types import SimpleNamespace

import pytest

from acapilot import cli, terminal
from acapilot.config import Config


# ---- cli ------------------------------------------------------------------------------------------------------
def test_flags_override_the_config_file(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('env = "dev"\nrefresh = 60\nparallel = 6\n', encoding="utf-8")
    cfg = cli.resolve(cli.build_parser().parse_args(
        ["--config", str(path), "-e", "uat", "-s", "SUB-A", "-s", "SUB-B", "--refresh", "3", "--parallel", "99",
         "--logs", "az", "--exec", "inline", "--ca-bundle", "/x.pem", "--no-update-check"]))
    assert cfg.env == "uat" and cfg.subscriptions == ["SUB-A", "SUB-B"]
    assert cfg.refresh == 10 and cfg.parallel == 32          # clamped to the allowed range
    assert cfg.logs == "az" and cfg.exec_mode == "inline" and cfg.ca_bundle == "/x.pem"
    assert cfg.check_updates is False


def test_read_only_flag_blocks_everything(tmp_path):
    cfg = cli.resolve(cli.build_parser().parse_args(["--config", str(tmp_path / "none.toml"), "--read-only"]))
    assert cfg.read_only == ["*"] and cfg.show_secrets is False and cfg.is_read_only("any-env")


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--version"])
    assert stop.value.code == 0
    from acapilot import __version__
    assert __version__ in capsys.readouterr().out


def test_write_config(tmp_path, capsys):
    target = tmp_path / "c.toml"
    cli.main(["--write-config", "--config", str(target)])
    assert target.exists() and str(target) in capsys.readouterr().out


@pytest.mark.parametrize("flag, action", [("--login", "login"), ("--logout", "logout")])
def test_login_and_logout_run_the_azure_cli(monkeypatch, flag, action):
    seen = []
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/az")
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, check: seen.append(cmd) or SimpleNamespace(returncode=0))
    cli.main([flag])
    assert seen == [["/usr/bin/az", action]]


def test_login_without_the_azure_cli_says_so(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit) as stop:
        cli.main(["--login"])
    assert "not found" in str(stop.value.code)


def test_failed_login_exits_with_the_reason(monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/az")
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, check: SimpleNamespace(returncode=2))
    with pytest.raises(SystemExit) as stop:
        cli.main(["--logout"])
    assert "exit code 2" in str(stop.value.code)


def test_export_ca_is_dispatched(monkeypatch, capsys, tmp_path):
    from acapilot import ca_bundle
    monkeypatch.setattr(ca_bundle, "export_windows_ca_bundle", lambda output: (tmp_path / "ca.pem", 42))
    cli.main(["export-ca", "--output", str(tmp_path / "ca.pem")])
    out = capsys.readouterr().out
    assert "Exported 42 trusted certificates" in out and "ca_bundle" in out


def test_export_ca_failure_is_reported(monkeypatch):
    from acapilot import ca_bundle

    def boom(output):
        raise OSError("Windows PowerShell was not found.")
    monkeypatch.setattr(ca_bundle, "export_windows_ca_bundle", boom)
    with pytest.raises(SystemExit) as stop:
        cli.main(["export-ca"])
    assert "PowerShell was not found" in str(stop.value.code)


def test_mock_mode_starts_the_ui_with_the_mock_backend(monkeypatch, tmp_path):
    started = {}

    class FakeApp:
        return_code = 0

        def __init__(self, az, *args, config=None):
            started.update(az=type(az).__name__, config=config)

        def run(self):
            started["ran"] = True
    import acapilot.ui.app as ui_app
    monkeypatch.setattr(ui_app, "Acapilot", FakeApp)
    cli.main(["--mock", "--config", str(tmp_path / "none.toml")])
    assert started["az"] == "MockAzure" and started["ran"] and isinstance(started["config"], Config)


def test_a_crashed_ui_returns_its_exit_code(monkeypatch, tmp_path):
    class Crashed:
        return_code = 1

        def __init__(self, *a, **k):
            pass

        def run(self):
            pass
    import acapilot.ui.app as ui_app
    monkeypatch.setattr(ui_app, "Acapilot", Crashed)
    with pytest.raises(SystemExit) as stop:
        cli.main(["--mock", "--config", str(tmp_path / "none.toml")])
    assert stop.value.code == 1


# ---- terminal -------------------------------------------------------------------------------------------------
class Recorder:
    def __init__(self):
        self.calls = []

    def run(self, cmd, **kw):
        self.calls.append(("run", cmd, kw.get("input")))
        return SimpleNamespace(returncode=0)

    def popen(self, cmd, **kw):
        self.calls.append(("popen", cmd, None))
        return SimpleNamespace()


def test_clipboard_on_linux_uses_the_first_available_tool(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(terminal.os, "name", "posix")
    monkeypatch.setattr(terminal.sys, "platform", "linux")
    monkeypatch.setattr(terminal.shutil, "which", lambda name: "/usr/bin/xclip" if name == "xclip" else None)
    monkeypatch.setattr(terminal.subprocess, "run", rec.run)
    assert terminal.native_copy("hello") is True
    assert rec.calls == [("run", ["xclip", "-selection", "clipboard"], b"hello")]


def test_clipboard_without_any_tool_reports_false(monkeypatch):
    monkeypatch.setattr(terminal.os, "name", "posix")
    monkeypatch.setattr(terminal.sys, "platform", "linux")
    monkeypatch.setattr(terminal.shutil, "which", lambda name: None)
    assert terminal.native_copy("hello") is False


def test_clipboard_on_macos(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(terminal.os, "name", "posix")
    monkeypatch.setattr(terminal.sys, "platform", "darwin")
    monkeypatch.setattr(terminal.subprocess, "run", rec.run)
    assert terminal.native_copy("hi") is True and rec.calls[0][1] == ["pbcopy"]


def test_clipboard_errors_never_raise(monkeypatch):
    def broken(*a, **k):
        raise OSError("no clipboard")
    monkeypatch.setattr(terminal.os, "name", "posix")
    monkeypatch.setattr(terminal.sys, "platform", "darwin")
    monkeypatch.setattr(terminal.subprocess, "run", broken)
    assert terminal.native_copy("hi") is False


def test_new_terminal_prefers_tmux(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(terminal.os, "name", "posix")
    monkeypatch.setenv("TMUX", "/tmp/tmux-1/default,1,0")
    monkeypatch.setattr(terminal.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(terminal.subprocess, "Popen", rec.popen)
    where = terminal.open_in_new_terminal("shell: app", ["az", "containerapp", "exec", "-n", "my app"])
    assert where == "a new tmux window"
    assert rec.calls[0][1][:3] == ["tmux", "new-window", "-n"] and "'my app'" in rec.calls[0][1][-1]


def test_new_terminal_on_a_linux_desktop(monkeypatch):
    rec = Recorder()
    monkeypatch.setattr(terminal.os, "name", "posix")
    monkeypatch.setattr(terminal.sys, "platform", "linux")
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setattr(terminal.shutil, "which", lambda name: "/usr/bin/xterm" if name == "xterm" else None)
    monkeypatch.setattr(terminal.subprocess, "Popen", rec.popen)
    assert terminal.open_in_new_terminal("t", ["sh"]) == "a new xterm window"
    assert rec.calls[0][1][:2] == ["xterm", "-e"]


def test_new_terminal_without_any_option_raises(monkeypatch):
    monkeypatch.setattr(terminal.os, "name", "posix")
    monkeypatch.setattr(terminal.sys, "platform", "linux")
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with pytest.raises(RuntimeError):
        terminal.open_in_new_terminal("t", ["sh"])


@pytest.mark.skipif(sys.platform == "win32", reason="termios path is POSIX only")
def test_flushing_console_input_never_raises():
    terminal._flush_console_input()
