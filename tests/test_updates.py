"""Update check against the internal Chocolatey feed, and the upgrade hand-off."""
import asyncio
import base64
import os
import sys
from types import SimpleNamespace

import pytest
from test_ui import wait_until

from acapilot import updates
from acapilot.cli import build_parser, resolve
from acapilot.config import Config
from acapilot.mock import MockAzure
from acapilot.ui.app import Acapilot


def fake_run(stdout="", returncode=0, calls=None):
    def run(cmd, **kw):
        if calls is not None:
            calls.append(cmd)
        return SimpleNamespace(stdout=stdout, returncode=returncode)
    return run


def test_version_parsing_and_comparison():
    assert updates.parse_version("0.1.8") == (0, 1, 8)
    assert updates.parse_version("v1.2.3") == (1, 2, 3)
    assert updates.parse_version("1.0.0-beta1") is None and updates.parse_version("") is None
    assert updates.is_newer("0.1.8", "0.1.7") and updates.is_newer("0.10.0", "0.9.99")
    assert not updates.is_newer("0.1.7", "0.1.7") and not updates.is_newer("0.1.6", "0.1.7")
    assert not updates.is_newer("garbage", "0.1.7")


def test_latest_version_reads_choco_output_and_picks_highest():
    out = "other|9.9.9\nacapilot|0.1.7\nacapilot|0.1.8\n"
    calls = []
    got = updates.latest_version("internal", which=lambda n: "choco", run=fake_run(out, calls=calls))
    assert got == "0.1.8"
    assert calls[0][:2] == ["choco", "search"] and "--source" in calls[0] and "internal" in calls[0]


def test_latest_version_is_quiet_when_choco_cannot_answer():
    assert updates.latest_version(which=lambda n: None) is None
    assert updates.latest_version(which=lambda n: "choco", run=fake_run("", returncode=1)) is None
    assert updates.latest_version("bad source; rm -rf", which=lambda n: "choco", run=fake_run("acapilot|1.0.0")) is None

    def boom(cmd, **kw):
        raise OSError("no such file")
    assert updates.latest_version(which=lambda n: "choco", run=boom) is None


def test_check_only_reports_newer_versions():
    kw = dict(which=lambda n: "choco")
    info = updates.check("0.1.7", "https://nexus.example/repo", run=fake_run("acapilot|0.1.8"), **kw)
    assert info and info.latest == "0.1.8"
    assert info.command == "choco upgrade acapilot -y --version 0.1.8 --source https://nexus.example/repo"
    assert updates.check("0.1.8", run=fake_run("acapilot|0.1.8"), **kw) is None
    assert updates.check("0.1.9", run=fake_run("acapilot|0.1.8"), **kw) is None


def test_upgrade_command_rejects_shell_metacharacters():
    assert updates.upgrade_command() == "choco upgrade acapilot -y"
    for bad in ("x; calc", "x | y", "$(whoami)", "'quoted'", '"q"', "a`b", "-x", "<in", "out>"):
        with pytest.raises(ValueError):
            updates.upgrade_command(bad)


def test_upgrade_script_waits_for_exit_then_upgrades():
    script = updates.upgrade_script("internal", 4321)
    lines = script.splitlines()
    assert lines[0].startswith("Wait-Process -Id 4321")
    assert "choco upgrade acapilot -y --source internal" in lines
    assert lines.index("choco upgrade acapilot -y --source internal") > 0


@pytest.mark.parametrize("source, quoted", [
    ("@internal", "'@internal'"),                       # bare @x is splatting in PowerShell
    (r"D:\My Packages", r"'D:\My Packages'"),
    ("https://feed/x?a=1&b=2#top", "'https://feed/x?a=1&b=2#top'"),
    ("internal", "internal"),
])
def test_upgrade_script_single_quotes_sources_powershell_would_reinterpret(source, quoted):
    command = f"choco upgrade acapilot -y --version 0.1.2 --source {quoted}"
    assert command in updates.upgrade_script(source, 1, "0.1.2").splitlines()
    # the copyable command still works in cmd too: double quotes, and @ no longer goes out bare
    shown = updates.upgrade_command(source, "0.1.2")
    assert shown.endswith(f'--source "{source}"' if quoted != source else f"--source {source}")


@pytest.mark.skipif(os.name != "nt", reason="upgrade launcher is Windows only")
def test_launch_upgrade_encodes_the_script(monkeypatch):
    seen = {}
    monkeypatch.setattr(updates.subprocess, "Popen", lambda cmd, **kw: seen.update(cmd=cmd))
    updates.launch_upgrade("internal", 99)
    outer = seen["cmd"][-1]
    encoded = outer.split("'-EncodedCommand','")[1].split("'")[0]
    assert "Wait-Process -Id 99" in base64.b64decode(encoded).decode("utf-16-le")
    assert "-Verb RunAs" in outer


def test_dev_checkouts_are_not_treated_as_chocolatey_installs():
    assert not updates.installed_via_choco(sys.executable)


def test_update_settings_come_from_config_and_flags(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('check_updates = false\nupdate_source = "internal"\n', encoding="utf-8")
    cfg = resolve(build_parser().parse_args(["--config", str(path)]))
    assert cfg.check_updates is False and cfg.update_source == "internal"
    cfg = resolve(build_parser().parse_args(["--config", str(path), "--update-source", "https://x/y"]))
    assert cfg.update_source == "https://x/y"
    assert Config().check_updates is True
    assert resolve(build_parser().parse_args(["--no-update-check"])).check_updates is False


def test_header_shows_pending_update_and_u_key_is_wired():
    async def scenario():
        app = Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: getattr(app.screen, "_loaded_at", 0)), "apps never loaded"
            screen = app.screen
            assert dict((label, value) for label, value, _ in screen.info_rows())["Version"].count("↑") == 0
            app.update_info = updates.UpdateInfo("0.1.7", "0.1.8", "choco upgrade acapilot -y")
            version = dict((label, value) for label, value, _ in screen.info_rows())["Version"]
            assert "0.1.8" in version and "U" in version
            await pilot.press("U")
            # mock mode explains what would happen
            assert await wait_until(pilot, lambda: any("would check the internal feed" in n.text
                                                       for n in app.notification_history))
    asyncio.run(scenario())


def test_local_package_folders_are_valid_sources():
    for path in (r"C:\packages", r"C:\path\to\packages", r"\\fileserver\choco\acapilot", r"D:\My Packages"):
        assert updates.valid_source(path), path
    assert updates.upgrade_command(r"C:\packages") == r"choco upgrade acapilot -y --source C:\packages"
    assert updates.upgrade_command(r"D:\My Packages") == r'choco upgrade acapilot -y --source "D:\My Packages"'
    assert updates.upgrade_command("https://feed/x?a=1&b=2").endswith('"https://feed/x?a=1&b=2"')
    calls = []
    got = updates.latest_version(r"C:\packages", which=lambda n: "choco",
                                 run=fake_run("acapilot|0.1.9\n", calls=calls))
    assert got == "0.1.9" and calls[0][-2:] == ["--source", r"C:\packages"]


def test_lookup_explains_why_nothing_was_found():
    choco = dict(which=lambda n: "choco")
    assert "not found" in updates.lookup(which=lambda n: None).error
    assert updates.lookup(run=fake_run(""), **choco) == updates.Lookup(latest=None, error="")
    failed = updates.lookup("internal", run=lambda cmd, **kw: SimpleNamespace(
        returncode=1, stdout="", stderr="Unable to load the service index for source https://feed"), **choco)
    assert failed.latest is None and "service index" in failed.error
    assert "not a valid" in updates.lookup("x; calc", **choco).error


def test_manual_check_says_what_it_found(monkeypatch):
    async def scenario(result, expect):
        app = Acapilot(MockAzure(), "dev", [], 30, 8, "sh", False, "auto",
                       config=Config(update_source=r"C:\packages", check_updates=False))
        monkeypatch.setattr(updates, "lookup", lambda source: result)
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: getattr(app.screen, "_loaded_at", 0)), "apps never loaded"
            app.check_for_updates(manual=True)
            assert await wait_until(pilot, lambda: expect in " ".join(n.text for n in app.notification_history))
            messages = " ".join(n.text for n in app.notification_history)
            assert expect in messages, messages
            return app
    asyncio.run(scenario(updates.Lookup(latest="0.0.1"), "Newest in 'C:\\packages': 0.0.1"))
    asyncio.run(scenario(updates.Lookup(error="choco search failed: boom"), "Could not check"))
    app = asyncio.run(scenario(updates.Lookup(latest="99.0.0"), "acapilot 99.0.0 is available"))
    assert app.update_info.command == r"choco upgrade acapilot -y --version 99.0.0 --source C:\packages"


def test_u_asks_for_the_package_folder_and_saves_it(tmp_path, monkeypatch):
    from acapilot import config as config_mod
    from acapilot.ui.modals import PackageFolderScreen
    config_path = tmp_path / "config.toml"
    config_path.write_text('env = "dev"\n\n[theme]\nlabel = "#ff0000"\n', encoding="utf-8")
    asked = []

    def fake_lookup(source):
        asked.append(source)
        return updates.Lookup(latest="0.0.1" if source else None)
    monkeypatch.setattr(updates, "lookup", fake_lookup)

    async def scenario():
        cfg = config_mod.load(str(config_path))
        cfg.check_updates = False
        app = Acapilot(MockAzure(), "dev", [], 30, 8, "sh", False, "auto", config=cfg)
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: getattr(app.screen, "_loaded_at", 0)), "apps never loaded"
            app.check_for_updates(manual=True)
            assert await wait_until(pilot, lambda: isinstance(app.screen, PackageFolderScreen)
                             and app.screen.query("#package-folder"))
            assert isinstance(app.screen, PackageFolderScreen)
            box = app.screen.query_one("#package-folder")
            assert box.value == r"C:\packages\acapilot"
            box.value = r"\\fileserver\tools\acapilot"
            await pilot.press("enter")
            assert await wait_until(pilot, lambda: not isinstance(app.screen, PackageFolderScreen)
                             and any("Newest in" in n.text for n in app.notification_history))
            assert not isinstance(app.screen, PackageFolderScreen)
            assert app.config.update_source == r"\\fileserver\tools\acapilot"
            assert any("Newest in" in n.text for n in app.notification_history)
    asyncio.run(scenario())
    assert asked == ["", r"\\fileserver\tools\acapilot"]
    saved = config_mod.load(str(config_path))
    assert saved.update_source == r"\\fileserver\tools\acapilot" and saved.theme == {"label": "#ff0000"}


def test_folder_prompt_rejects_unsafe_values():
    from acapilot.ui.modals import PackageFolderScreen

    async def scenario():
        app = Acapilot(MockAzure(), "dev", [], 30, 8, "sh", True, "auto", config=Config())
        async with app.run_test(size=(160, 40)) as pilot:
            assert await wait_until(pilot, lambda: getattr(app.screen, "_loaded_at", 0)), "apps never loaded"
            results = []
            app.push_screen(PackageFolderScreen(), results.append)
            assert await wait_until(pilot, lambda: isinstance(app.screen, PackageFolderScreen)
                             and app.screen.query("#package-folder"))
            app.screen.query_one("#package-folder").value = "C:\\x; calc"
            await pilot.press("enter")
            await pilot.pause(0.3)  # settle: checking the unsafe value is NOT accepted
            assert isinstance(app.screen, PackageFolderScreen) and not results
            await pilot.press("escape")
            assert await wait_until(pilot, lambda: results == [None])
            assert results == [None]
    asyncio.run(scenario())


def test_retired_builds_from_before_0_1_0_are_never_offered():
    assert updates.is_retired("0.9.25") and updates.is_retired("0.5.0")
    assert not updates.is_retired("0.1.3") and not updates.is_retired("0.10.0") and not updates.is_retired("1.0.1")
    feed = "acapilot|0.9.25\nacapilot|0.1.0\nacapilot|0.1.2\n"
    assert updates.latest_version(which=lambda n: "choco", run=fake_run(feed)) == "0.1.2"
    only_old = "acapilot|0.9.25\n"
    assert updates.check("0.1.0", which=lambda n: "choco", run=fake_run(only_old)) is None


def test_upgrade_is_pinned_to_the_offered_version():
    assert updates.upgrade_command("", "0.1.2") == "choco upgrade acapilot -y --version 0.1.2"
    with pytest.raises(ValueError):
        updates.upgrade_command("", "0.1.2; calc")
    script = updates.upgrade_script("internal", 7, "0.1.2")
    assert "choco upgrade acapilot -y --version 0.1.2 --source internal" in script.splitlines()


def test_withdrawn_1_0_0_is_never_offered_and_its_installs_move_back():
    assert updates.is_retired("1.0.0") and not updates.is_retired("0.1.1")
    assert updates._best_version("acapilot|1.0.0\nacapilot|0.1.1\n") == "0.1.1"
    assert updates.should_offer("0.1.1", "1.0.0")        # a 1.0.0 install is offered the real line
    assert updates.should_offer("0.1.1", "0.9.25")
    assert not updates.should_offer("0.1.1", "0.1.1")
    assert not updates.should_offer("0.1.0", "0.1.1")    # never an ordinary downgrade
    assert updates.upgrade_command("", "0.1.1", allow_downgrade=True) == \
        "choco upgrade acapilot -y --version 0.1.1 --allow-downgrade"


def test_per_user_copies_are_recognised_and_told_how_to_upgrade(monkeypatch, tmp_path):
    import os
    monkeypatch.setattr(updates.os, "name", "nt")
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    local = tmp_path / "AppData" / "Local"            # a real absolute path, on Windows and Linux alike
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    assert updates.installed_portable(str(local / "Programs" / "acapilot" / "acapilot.exe"))
    # forward slashes or a trailing separator in LOCALAPPDATA must not matter
    monkeypatch.setenv("LOCALAPPDATA", str(local).replace(os.sep, "/") + "/")
    assert updates.installed_portable(os.path.join(str(local), "Programs", "acapilot", "acapilot.exe"))
    assert not updates.installed_portable(str(tmp_path / "other" / "acapilot.exe"))
    assert not updates.installed_portable(str(local / "Programs" / "acapilot-old" / "acapilot.exe"))
    assert "install.ps1 -Portable" in updates.PORTABLE_UPGRADE and updates.RELEASES_URL in updates.PORTABLE_UPGRADE
