"""Update check and upgrade hand-off for installs that come from an internal Chocolatey feed.

acapilot never downloads or replaces its own executable. It asks Chocolatey, which already knows the
internal feed and how to authenticate to it, what the newest published version is. When the user
confirms, a separate elevated PowerShell window waits for acapilot to exit and then runs
``choco upgrade``. That order matters: Windows cannot overwrite an executable that is still running.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

PACKAGE = "acapilot"
INSTALL_DIR_NAME = "acapilot"  # matches chocolateyinstall.ps1: %ProgramData%\acapilot
CHECK_TIMEOUT = 45

# Source names, feed URLs and Windows folder paths (C:\packages, \\server\share). No quotes, $, `, ;, |,
# < or >, so nothing a shell could act on even inside the double quotes used for paths with spaces.
_SAFE_SOURCE = re.compile(r"^[\w.:/\\@%+~=?&# -]+$")


@dataclass
class UpdateInfo:
    current: str
    latest: str
    command: str


def parse_version(text: str | None) -> tuple[int, ...] | None:
    """'0.9.18' -> (0, 9, 18). Pre-release suffixes and anything unparseable return None."""
    match = re.fullmatch(r"\s*v?(\d+(?:\.\d+){0,3})\s*", text or "")
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


# Versions released by mistake and withdrawn: 1.0.0 was bumped by a pull request whose description mentioned
# "[major]". Never offered as an upgrade, and an install of one is moved back to the current line.
WITHDRAWN = {(1, 0, 0)}


def is_retired(version: str | None) -> bool:
    """0.5.x-0.9.x (private builds before versioning restarted at 0.1.0) and withdrawn versions.

    Never offered as upgrades. Remove the 0.5-0.9 rule before the version line itself reaches 0.5.0, and 1.0.0
    from WITHDRAWN before the first real 1.0.0.
    """
    parsed = parse_version(version)
    return bool(parsed and ((parsed[0] == 0 and 5 <= parsed[1] <= 9) or parsed in WITHDRAWN))


def should_offer(latest: str | None, current: str | None) -> bool:
    """Offer `latest` when it is newer, or when `current` is a retired/withdrawn build (moving back is the fix)."""
    if not latest or latest.strip() == (current or "").strip():
        return False
    return is_newer(latest, current) or (is_retired(current) and not is_retired(latest))


def is_newer(latest: str | None, current: str | None) -> bool:
    new, old = parse_version(latest), parse_version(current)
    return bool(new and old and new > old)


def valid_source(source: str) -> bool:
    source = (source or "").strip()
    return not source or (bool(_SAFE_SOURCE.match(source)) and not source.startswith("-"))


def describe_source(source: str) -> str:
    return f"'{source.strip()}'" if (source or "").strip() else "your configured Chocolatey sources"


# Characters that end or change an unquoted argument: a space splits it, & and # mean something to cmd or
# PowerShell, and a leading @ is splatting / an array in PowerShell (@feed would expand to nothing).
_NEEDS_QUOTES = " &#@'\""


def _quoted(source: str, powershell: bool = False) -> str:
    """The source as one argument. PowerShell gets single quotes (fully literal there); the copyable command keeps
    double quotes, which work in cmd too and are literal in PowerShell here because $ and ` are never allowed."""
    source = source.strip()
    if not any(ch in source for ch in _NEEDS_QUOTES):
        return source
    if powershell:
        return "'" + source.replace("'", "''") + "'"
    return f'"{source}"'


def upgrade_command(source: str = "", version: str = "", allow_downgrade: bool = False,
                    powershell: bool = False) -> str:
    """The command a person could run by hand, also shown in the confirmation dialog.

    With a version, the upgrade is pinned to it, so a retired 0.9.x package left in a feed is never picked.
    powershell=True quotes the source for the generated PowerShell script (single quotes).
    """
    if not valid_source(source):
        raise ValueError(f"unsupported update source: {source!r}")
    if version and not parse_version(version):
        raise ValueError(f"unsupported version: {version!r}")
    source = (source or "").strip()
    return (f"choco upgrade {PACKAGE} -y" + (f" --version {version.strip()}" if version else "")
            + (" --allow-downgrade" if allow_downgrade and version else "")
            + (f" --source {_quoted(source, powershell)}" if source else ""))


def _quiet_flags() -> dict:
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


@dataclass
class Lookup:
    latest: str | None = None   # newest version the source offers, None when it has no acapilot package
    error: str = ""             # why the source could not be asked; empty on success


def lookup(source: str = "", *, which=shutil.which, run=subprocess.run) -> Lookup:
    """Ask Chocolatey for the newest acapilot on `source` (a feed name, URL or package folder)."""
    source = (source or "").strip()
    choco = which("choco")
    if not choco:
        return Lookup(error="Chocolatey (choco) was not found on PATH")
    if not valid_source(source):
        return Lookup(error=f"update_source {source!r} is not a valid Chocolatey source name, URL or folder")
    cmd = [choco, "search", PACKAGE, "--exact", "--limit-output"]
    if source:
        cmd += ["--source", source]
    try:
        result = run(cmd, capture_output=True, text=True, timeout=CHECK_TIMEOUT,
                     stdin=subprocess.DEVNULL, **_quiet_flags())
    except (OSError, subprocess.SubprocessError) as exc:
        return Lookup(error=f"could not run choco: {exc}")
    if result.returncode:
        detail = next((x.strip() for x in f"{getattr(result, 'stderr', '') or ''}\n{result.stdout or ''}".splitlines()
                       if x.strip()), f"exit code {result.returncode}")
        return Lookup(error=f"choco search failed: {detail[:200]}")
    return Lookup(latest=_best_version(result.stdout))


def latest_version(source: str = "", *, which=shutil.which, run=subprocess.run) -> str | None:
    """Newest version of the package on the feed, or None if Chocolatey cannot answer."""
    return lookup(source, which=which, run=run).latest


def _best_version(stdout: str | None) -> str | None:
    best: str | None = None
    for line in (stdout or "").splitlines():
        name, _, version = line.strip().partition("|")
        if name.lower() == PACKAGE and parse_version(version) and not is_retired(version):
            if best is None or parse_version(version) > parse_version(best):
                best = version.strip()
    return best


def check(current: str, source: str = "", **kw) -> UpdateInfo | None:
    """UpdateInfo when the feed offers a newer version than `current`, otherwise None."""
    latest = latest_version(source, **kw)
    if should_offer(latest, current):
        return UpdateInfo(current, latest, upgrade_command(source, latest, is_retired(current)))
    return None


def choco_available() -> bool:
    return shutil.which("choco") is not None


RELEASES_URL = "https://github.com/andetejas/acapilot/releases/latest"


def installed_portable(executable: str | None = None) -> bool:
    """True for the per-user copy install.ps1 -Portable puts in %LOCALAPPDATA%\\Programs\\acapilot (no admin)."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return False
    local = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return _inside(executable or sys.executable, os.path.join(local, "Programs", INSTALL_DIR_NAME))


PORTABLE_UPGRADE = ("This is a per-user copy (installed without admin rights). To upgrade, download the new "
                    f"acapilot-X.Y.Z-windows.zip from {RELEASES_URL}, extract it and run:\n"
                    "  powershell -ExecutionPolicy Bypass -File .\\install.ps1 -Portable")


def installed_via_choco(executable: str | None = None) -> bool:
    """True for the Chocolatey-installed exe (%ProgramData%\\acapilot\\acapilot.exe), not a dev checkout."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return False
    root = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), INSTALL_DIR_NAME)
    return _inside(executable or sys.executable, root)


def _inside(path: str, folder: str) -> bool:
    """True when path is inside folder. Both sides are made absolute and normalised the same way first:
    on Windows abspath adds the drive letter, so comparing only one absolute side never matches."""
    exe = os.path.normcase(os.path.abspath(path))
    root = os.path.normcase(os.path.abspath(folder)).rstrip("\\/")
    return exe.startswith(root + os.sep)


def upgrade_script(source: str, pid: int, version: str = "", allow_downgrade: bool = False) -> str:
    """PowerShell that waits for acapilot to exit, upgrades, and keeps the window open to show the result."""
    command = upgrade_command(source, version, allow_downgrade, powershell=True)
    return "\n".join([
        f"Wait-Process -Id {int(pid)} -ErrorAction SilentlyContinue",
        "Write-Host 'Upgrading acapilot...' -ForegroundColor Cyan",
        command,
        "if ($LASTEXITCODE -eq 0) { Write-Host 'Done. Start acapilot again to use the new version.' "
        "-ForegroundColor Green } else { Write-Host \"Upgrade failed (exit code $LASTEXITCODE).\" "
        "-ForegroundColor Red }",
        "Read-Host 'Press Enter to close'",
    ])


def launch_upgrade(source: str = "", pid: int | None = None, version: str = "",
                   allow_downgrade: bool = False) -> None:
    """Open an elevated PowerShell (UAC prompt) that upgrades once this process has exited."""
    if os.name != "nt":
        raise RuntimeError("automatic upgrade is only available on Windows")
    script = upgrade_script(source, pid or os.getpid(), version, allow_downgrade)
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    outer = (f"Start-Process powershell -Verb RunAs -ArgumentList "
             f"'-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{encoded}'")
    subprocess.Popen(["powershell", "-NoProfile", "-Command", outer],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.CREATE_NO_WINDOW)
