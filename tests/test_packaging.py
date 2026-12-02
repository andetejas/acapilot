"""Packaging guards: the Windows scripts must load in Windows PowerShell 5.1 and in Chocolatey.

Windows PowerShell 5.1 reads a .ps1 file without a byte-order mark as the ANSI code page, so a single
non-ASCII character (an em dash, a curly quote) corrupts the script. That is how chocolateyInstall.ps1
failed to install in the 0.9.21 release check.
"""
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import sys
import zipfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = sorted([*ROOT.glob("*.ps1"), *ROOT.glob("scripts/*.ps1")])


def test_there_are_scripts_to_check():
    names = {p.name for p in SCRIPTS}
    assert {"chocolateyinstall.ps1", "chocolateyuninstall.ps1", "install.ps1", "package-nuget.ps1"} <= names


@pytest.mark.parametrize("path", SCRIPTS + [ROOT / "acapilot.nuspec"], ids=lambda p: p.name)
def test_windows_scripts_are_plain_ascii(path):
    for number, line in enumerate(path.read_bytes().split(b"\n"), 1):
        bad = [chr(b) for b in line if b > 127]
        assert not bad, f"{path.name}:{number} has non-ASCII bytes; Windows PowerShell 5.1 would misread it"


@pytest.mark.skipif(not shutil.which("pwsh"), reason="PowerShell (pwsh) is not installed")
@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_windows_scripts_parse(path):
    command = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
               f"'{path}', [ref]$null, [ref]$e); $e | ForEach-Object {{ \"$($_.Extent.StartLineNumber): "
               "$($_.Message)\" }; exit $e.Count")
    result = subprocess.run(["pwsh", "-NoProfile", "-Command", command], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, f"{path.name} does not parse:\n{result.stdout}{result.stderr}"


def nuspec_schema():
    """NuGet's own nuspec schema (tests/data/nuspec.xsd), the one `nuget pack` validates against."""
    from lxml import etree
    text = (ROOT / "tests" / "data" / "nuspec.xsd").read_text(encoding="utf-8")
    namespace = re.search(r'xmlns="([^"]+)"', (ROOT / "acapilot.nuspec").read_text(encoding="utf-8")).group(1)
    return etree.XMLSchema(etree.fromstring(text.replace("{0}", namespace).encode("utf-8")))


def validate_nuspec(path):
    from lxml import etree
    schema = nuspec_schema()
    if not schema.validate(etree.parse(str(path))):
        raise AssertionError(f"{path} is rejected by nuget pack: {schema.error_log.last_error}")


def test_nuspec_passes_nugets_schema():
    """`nuget pack` refuses a nuspec that does not match its schema (0.9.22: packageSourceUrl)."""
    validate_nuspec(ROOT / "acapilot.nuspec")


def test_nuspec_links_the_repository_and_avoids_chocolatey_only_elements():
    nuspec = (ROOT / "acapilot.nuspec").read_text(encoding="utf-8")
    # GitHub Packages connects a NuGet package to its repository (and its private access) through this element.
    assert '<repository type="git" url="https://github.com/andetejas/acapilot" />' in nuspec
    assert "<packageSourceUrl" not in nuspec, "nuget pack rejects Chocolatey-only <packageSourceUrl>"


def test_every_module_is_in_the_pyinstaller_spec():
    spec = (ROOT / "acapilot.spec").read_text(encoding="utf-8")
    package = ROOT / "src" / "acapilot"
    modules = {".".join(("acapilot", *p.relative_to(package).with_suffix("").parts)).replace(".__init__", "")
               for p in package.rglob("*.py") if p.name != "__main__.py"}
    missing = sorted(m for m in modules if f'"{m}"' not in spec)
    assert not missing, f"add to hiddenimports in acapilot.spec: {missing}"


def test_portable_installer_stages_and_atomically_replaces_executable():
    script = (ROOT / "scripts" / "install.ps1").read_text(encoding="ascii")
    assert "Install-PortableExecutable" in script
    assert "[IO.File]::Replace($staged, $destination, $backup)" in script
    assert "catch [IO.IOException]" in script
    assert "Close acapilot if it is open" in script
    assert "The existing copy was left intact." in script


FAKE_NUGET = r"""#!/usr/bin/env python3
# Stand-in for nuget.exe: enforce NuGet's schema like `nuget pack`, then zip the staging folder.
import os, re, sys, zipfile
from lxml import etree
args = sys.argv[1:]
assert args[0] == "pack", args
nuspec, out = args[1], args[args.index("-OutputDirectory") + 1]
text = open(os.environ["NUSPEC_XSD"], encoding="utf-8").read()
ns = re.search(r'xmlns="([^"]+)"', open(nuspec, encoding="utf-8-sig").read()).group(1)
schema = etree.XMLSchema(etree.fromstring(text.replace("{0}", ns).encode()))
doc = etree.parse(nuspec)
if not schema.validate(doc):
    print(schema.error_log.last_error); sys.exit(1)
meta = doc.getroot()[0]
get = lambda name: meta.find("{%s}%s" % (ns, name)).text
root = os.path.dirname(nuspec)
with zipfile.ZipFile(os.path.join(out, f"{get('id')}.{get('version')}.nupkg"), "w") as z:
    z.write(nuspec, os.path.basename(nuspec))
    for base, _, files in os.walk(os.path.join(root, "tools")):
        for f in files:
            full = os.path.join(base, f)
            z.write(full, os.path.relpath(full, root).replace(os.sep, "/"))
"""

FAKE_CHOCO = """#!/usr/bin/env bash
echo "$*" >> "$CHOCO_LOG"
"""


@pytest.mark.skipif(not shutil.which("pwsh") or os.name == "nt", reason="needs pwsh on Linux/macOS")
def test_release_pipeline_end_to_end(tmp_path):
    """package-nuget.ps1 -> package-release.ps1 -> install.ps1, with nuget and choco stand-ins."""
    pytest.importorskip("lxml")
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "dist").mkdir()
    for name in ("acapilot.nuspec", "chocolateyinstall.ps1", "chocolateyuninstall.ps1"):
        shutil.copy(ROOT / name, repo / name)
    for script in (ROOT / "scripts").glob("*.ps1"):
        shutil.copy(script, repo / "scripts" / script.name)
    (repo / "dist" / "acapilot.exe").write_bytes(b"MZ fake exe")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("nuget", FAKE_NUGET.replace("/usr/bin/env python3", sys.executable)), ("choco", FAKE_CHOCO)):
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}", HOME=str(tmp_path / "home"),
               NUSPEC_XSD=str(ROOT / "tests" / "data" / "nuspec.xsd"), CHOCO_LOG=str(tmp_path / "choco.log"))

    def pwsh(*args, cwd=repo):
        result = subprocess.run(["pwsh", "-NoProfile", "-File", *map(str, args)], cwd=cwd, env=env,
                                capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, f"{args[0]} failed:\n{result.stdout}\n{result.stderr}"
        return result.stdout

    pwsh(repo / "scripts" / "package-nuget.ps1", "-Version", "1.2.3")
    nupkg = repo / "artifacts" / "acapilot.1.2.3.nupkg"
    with zipfile.ZipFile(nupkg) as z:
        names = set(z.namelist())
        staged = tmp_path / "staged.nuspec"
        staged.write_bytes(z.read("acapilot.nuspec"))
    assert {"tools/acapilot.exe", "tools/chocolateyInstall.ps1", "tools/chocolateyUninstall.ps1",
            "tools/acapilot.exe.ignore"} <= names
    validate_nuspec(staged)
    assert "<version>1.2.3</version>" in staged.read_text(encoding="utf-8-sig")

    pwsh(repo / "scripts" / "package-release.ps1", "-Version", "1.2.3")
    release = repo / "artifacts" / "acapilot-1.2.3-windows.zip"
    digest = hashlib.sha256(release.read_bytes()).hexdigest()
    assert (repo / "artifacts" / "acapilot-1.2.3-windows.zip.sha256").read_text().startswith(digest)
    extracted = tmp_path / "extracted"
    with zipfile.ZipFile(release) as z:
        assert set(z.namelist()) == {"acapilot.1.2.3.nupkg", "install.ps1", "INSTALL.txt"}
        z.extractall(extracted)

    packages = tmp_path / "team packages"
    pwsh(extracted / "install.ps1", "-PackageDir", packages, "-Yes", cwd=extracted)
    assert (packages / "acapilot.1.2.3.nupkg").exists()
    calls = (tmp_path / "choco.log").read_text().splitlines()
    assert any(c.startswith("source add") and str(packages) in c for c in calls)
    assert any(c.startswith("upgrade acapilot -y") and "--version=1.2.3" in c for c in calls)
    from acapilot.config import load
    assert load(str(tmp_path / "home" / ".acapilot" / "config.toml")).update_source == str(packages)


def test_install_script_skips_icacls_off_windows():
    """install.ps1 restricts the package folder with icacls (Windows only). The end-to-end test above runs the script
    under pwsh on Linux, where icacls does not exist, so the helper must return before calling it there."""
    text = (ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8")
    body = text.split("function Protect-Folder", 1)[1].split("\nfunction ", 1)[0]
    assert "Test-WindowsHost" in body and "icacls" in body
    # the first mention of icacls is a comment; the call is the line that starts with "& icacls"
    assert body.index("if (-not (Test-WindowsHost))") < body.index("& icacls"), "check for Windows before icacls"
    assert "-ne 'Core') -or [bool]$IsWindows" in text   # Windows PowerShell 5.1 has no $IsWindows
