"""doctor warns when other users can write where acapilot or its Chocolatey source lives (shared AVD hosts)."""
from types import SimpleNamespace

from acapilot import doctor
from acapilot.config import Config

ADMINS = "S-1-5-32-544|2032127|Allow"           # FullControl
SYSTEM = "S-1-5-18|2032127|Allow"
USERS_READ = "S-1-5-32-545|1179817|Allow"       # ReadAndExecute, Synchronize
USERS_CREATE = "S-1-5-32-545|6|Allow"           # CreateFiles + AppendData (default on C:\\ subfolders)
EVERYONE_GENERIC_ALL = "S-1-1-0|268435456|Allow"
DOMAIN_USERS_MODIFY = "S-1-5-21-1-2-3-513|1245631|Allow"


def test_writable_by_others_finds_broad_write_rules():
    assert doctor.writable_by_others([ADMINS, SYSTEM, USERS_READ]) == []
    assert doctor.writable_by_others([ADMINS, USERS_CREATE]) == ["Users"]
    assert doctor.writable_by_others([EVERYONE_GENERIC_ALL, DOMAIN_USERS_MODIFY]) == ["Everyone", "Domain Users"]
    assert doctor.writable_by_others(["S-1-5-32-545|6|Deny", "garbage", "S-1-5-11|x|Allow"]) == []
    assert doctor.writable_by_others(["S-1-5-32-545|-536805376|Allow"]) == ["Users"]   # generic read+write


def _doctor(acl, update_source="", code=0):
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw.get("env", {}).get("ACAPILOT_ACL_PATH")))
        if cmd[0] == "powershell":
            return SimpleNamespace(returncode=code, stdout="\n".join(acl), stderr="denied" if code else "")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    d = doctor.Doctor(Config(update_source=update_source), None, which=lambda n: rf"C:\ProgramData\{n}\{n}.exe",
                      run=run, env={}, system="Windows")
    return d, calls


def test_check_warns_and_says_how_to_fix(monkeypatch):
    monkeypatch.setattr(doctor.os.path, "isdir", lambda p: True)
    d, calls = _doctor([ADMINS, SYSTEM, USERS_CREATE], update_source=r"C:\packages\acapilot")
    check = d.check_folder_permissions()
    assert check.status == doctor.WARN
    assert r"C:\packages\acapilot" in check.detail and "Users" in check.detail
    assert "icacls" in check.fix and "S-1-5-32-544" in check.fix
    # the folder is passed through the environment, never pasted into the PowerShell command
    assert {path for _, path in calls} >= {r"C:\packages\acapilot"}
    assert all(r"C:\packages" not in " ".join(cmd) for cmd, _ in calls)


def test_check_passes_for_locked_folders(monkeypatch):
    monkeypatch.setattr(doctor.os.path, "isdir", lambda p: True)
    d, _ = _doctor([ADMINS, SYSTEM, USERS_READ], update_source=r"\\fileserver\share\acapilot")
    assert d.check_folder_permissions().status == doctor.PASS


def test_check_is_windows_only():
    d = doctor.Doctor(Config(), None, which=lambda n: None, run=None, env={}, system="Linux")
    assert d.check_folder_permissions() is None


def test_a_failing_acl_read_becomes_a_warning_not_a_crash(monkeypatch):
    d, _ = _doctor([], code=1)
    results = {c.name: c for c in d.checks() if c.name.lower().startswith("folder")}
    assert list(results.values())[0].status == doctor.WARN
