"""`acapilot doctor`: check everything acapilot depends on and say how to fix what is wrong.

Each check returns PASS, WARN, FAIL, INFO or SKIP with a one-line detail and, when something is wrong, the fix.
Checks run in order and later ones are skipped when an earlier one they need failed (no Azure calls without a
sign-in). Nothing here changes anything: it only reads.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from . import __version__, glyphs, updates
from . import config as config_mod
from .crash import crash_dir, redact

PASS, WARN, FAIL, INFO, SKIP = "pass", "warn", "fail", "info", "skip"
MIN_AZ = (2, 60, 0)
GRAPH_COUNT = "resources | where type =~ 'microsoft.app/containerapps' | summarize apps = count()"
GRAPH_FIRST_APP = ("resources | where type =~ 'microsoft.app/containerapps' | project id | take 1")
TLS_FIX = ("Run: acapilot fix-certs  (it exports the certificates Windows already trusts, including your "
           "company proxy's, for the az CLI and checks the result). Then run acapilot doctor again. "
           "Certificate verification stays ON; do not turn it off.")
GRAPH_LOG_ENDPOINT = """resources
| where type =~ 'microsoft.app/containerapps'
| where isnotempty(properties.eventStreamEndpoint)
| project endpoint = tostring(properties.eventStreamEndpoint)
| take 1"""


@dataclass
class Check:
    name: str
    status: str
    detail: str = ""
    fix: str = ""


def _version(text: str) -> tuple[int, ...]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else ()


def _quiet() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


class Doctor:
    """Runs the checks. Everything external is injectable, so the checks can be tested without Azure."""

    def __init__(self, cfg: config_mod.Config, config_path: str | None = None, *, which=None,
                 run=subprocess.run, make_client: Callable | None = None, env=None, system: str | None = None,
                 live: bool = False, live_app: str = "", shapes_file: str = ""):
        self.cfg, self.config_path = cfg, config_path
        self.live, self.live_app, self.shapes_file = live, live_app, shapes_file
        self.which, self.run_process = (which or shutil.which), run
        self.make_client = make_client
        self.env = os.environ if env is None else env
        self.system = system or platform.system()
        self.az_path = ""
        self.signed_in = False
        self.client = None
        self.subscriptions: list[dict] = []

    # ---- helpers
    def _az(self, *args: str, timeout: int = 60):
        return self.run_process([self.az_path, *args], capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=timeout, stdin=subprocess.DEVNULL, **_quiet())

    def checks(self) -> Iterator[Check]:
        for name in ("acapilot", "config", "team_policy", "certificates", "az_cli", "sign_in", "azure_access",
                     "container_apps", "log_host", "log_token", "chocolatey", "update_source",
                     "folder_permissions", "terminal", "crash_logs", "live"):
            try:
                result = getattr(self, f"check_{name}")()
            except Exception as exc:  # a check must never stop the others
                result = Check(name.replace("_", " "), WARN, f"could not check: {redact(str(exc))[:200]}")
            if result is None:
                continue
            yield from result if isinstance(result, list) else [result]

    # ---- the checks
    def check_acapilot(self) -> Check:
        kind = "Windows executable" if getattr(sys, "frozen", False) else f"Python {sys.version.split()[0]}"
        return Check("acapilot", INFO, f"{__version__} · {kind} · {platform.system()} {platform.release()}")

    def check_config(self) -> Check:
        path, data, error = config_mod.read_raw(self.config_path)
        if data is None and not error:
            return Check("Config file", INFO, f"none at {path}; defaults are used",
                         "Optional: create one with  acapilot --write-config")
        if error:
            return Check("Config file", FAIL, f"{path} cannot be read: {error}",
                         "Fix the line shown, or rename the file to start again with defaults. On Windows, "
                         "write paths in single quotes: update_source = 'C:\\packages\\acapilot'")
        issues = config_mod.check(data)
        if issues:
            return Check("Config file", WARN, f"{path}: " + "; ".join(issues),
                         "acapilot uses the default for these settings until they are fixed.")
        return Check("Config file", PASS, f"{path} ({len(data)} setting{'s' if len(data) != 1 else ''})")

    def check_team_policy(self) -> Check:
        from . import governance
        if not hasattr(self.cfg, "governance"):
            governance.attach(self.cfg)
        policy = self.cfg.governance
        if not policy.valid:
            return Check("Team policy", FAIL, f"{policy.path}: invalid or unavailable; mutations are blocked",
                         "Restore a valid policy file or correct ACAPILOT_TEAM_POLICY.")
        return Check("Team policy", INFO, governance.summary(self.cfg))

    def check_certificates(self) -> list[Check]:
        out = []
        proxy = self.env.get("HTTPS_PROXY") or self.env.get("https_proxy") or self.env.get("HTTP_PROXY")
        if proxy:
            out.append(Check("Proxy", INFO, f"HTTPS proxy {re.sub(r'//[^@/]*@', '//***@', proxy)}"))
        bundle = self.cfg.ca_bundle or self.env.get("ACAPILOT_CA_BUNDLE") or self.env.get("REQUESTS_CA_BUNDLE")
        if bundle:
            if os.path.isfile(bundle):
                out.append(Check("CA bundle", PASS, bundle))
            else:
                out.append(Check("CA bundle", FAIL, f"{bundle} does not exist",
                                 "Point ca_bundle (or ACAPILOT_CA_BUNDLE) at your company's PEM certificate file."))
        return out

    def check_az_cli(self) -> list[Check]:
        self.az_path = self.which("az") or ""
        if not self.az_path:
            return [Check("Azure CLI", FAIL, "az was not found on PATH",
                          "Install it from https://aka.ms/installazurecliwindows, open a new terminal, "
                          "then run  acapilot --login")]
        result = self._az("version", "--output", "json", timeout=60)
        if result.returncode:
            return [Check("Azure CLI", FAIL, f"az version failed: {(result.stderr or result.stdout).strip()[:200]}",
                          "Reinstall or repair the Azure CLI.")]
        data = json.loads(result.stdout or "{}")
        version = str(data.get("azure-cli", "?"))
        out = []
        if _version(version) and _version(version) < MIN_AZ:
            out.append(Check("Azure CLI", WARN, f"{version} at {self.az_path} is old",
                             f"Update to {'.'.join(map(str, MIN_AZ))} or newer:  az upgrade"))
        else:
            out.append(Check("Azure CLI", PASS, f"{version} at {self.az_path}"))
        extensions = data.get("extensions") or {}
        if "containerapp" in extensions:
            out.append(Check("containerapp extension", PASS, str(extensions["containerapp"])))
        else:
            out.append(Check("containerapp extension", INFO, "not installed as an extension",
                             "Used for the log fallback and shells. If 'az containerapp -h' fails, run  "
                             "az extension add --name containerapp"))
        return out

    def check_sign_in(self) -> Check | None:
        if not self.az_path:
            return Check("Azure sign-in", SKIP, "needs the Azure CLI")
        result = self._az("account", "show", "--output", "json", timeout=60)
        if result.returncode:
            text = (result.stderr or result.stdout or "").strip()
            if "certificate" in text.lower() or "ssl" in text.lower():
                return Check("Azure sign-in", FAIL, redact(text)[:200], TLS_FIX)
            return Check("Azure sign-in", FAIL, redact(text)[:200] or "not signed in", "Run  acapilot --login")
        data = json.loads(result.stdout or "{}")
        self.signed_in = True
        user = (data.get("user") or {}).get("name", "?")
        return Check("Azure sign-in", PASS, f"{user} · default subscription {data.get('name', '?')}")

    def check_azure_access(self) -> list[Check]:
        if not self.signed_in or not self.make_client:
            return [Check("Azure access", SKIP, "needs a sign-in")] if self.az_path else []
        try:
            self.client = self.make_client()
            self.subscriptions = self.client.subscriptions()
        except Exception as exc:
            text = redact(str(exc))
            if "certificate" in text.lower() or "ssl" in text.lower():
                fix = ("Check that this device trusts its corporate proxy CA (the system trusted root store; ask IT "
                       "to deploy it). Then run: acapilot fix-certs. If IT gives you a PEM file, set it as "
                       "ca_bundle. Certificate verification stays ON.")
            elif "sign-in" in text.lower() or "az login" in text.lower():
                fix = "Run  acapilot --login"
            else:
                fix = "Check the VPN or proxy, then run acapilot doctor again."
            return [Check("Azure access", FAIL, text[:240], fix)]
        out = [Check("Azure access", PASS, f"{len(self.subscriptions)} enabled subscription"
                     f"{'s' if len(self.subscriptions) != 1 else ''} visible")]
        known = {s.get("subscriptionId", "").lower() for s in self.subscriptions} | \
                {s.get("displayName", "").lower() for s in self.subscriptions}
        missing = [x for x in self.cfg.subscriptions if x.lower() not in known]
        if missing:
            out.append(Check("Subscription filter", WARN, f"not found or not accessible: {', '.join(missing)}",
                             "Fix 'subscriptions' in the config file, or ask for Reader access."))
        return out

    def check_live(self) -> list[Check] | None:
        """--live: read one real app (GET only) and compare the shape of Azure's answers with the offline mock.

        Reports fields Azure sends as null and fields or types the mock never produces, so the next "works in the
        demo, empty on a real app" bug is found here. No values are printed or written, only field names and types.
        """
        if not self.live:
            return None
        if not self.client or not self.subscriptions:
            return [Check("Live check", SKIP, "needs a working Azure sign-in (see above)")]
        from . import shapes
        from .mock import MockAzure
        ids = [s["subscriptionId"] for s in self.subscriptions if s.get("subscriptionId")]
        wanted = self.live_app.replace("'", "")
        where = f"| where name =~ '{wanted}' " if wanted else ""
        query = ("resources | where type =~ 'microsoft.app/containerapps' " + where
                 + "| project id | order by id asc | take 1")
        try:
            rows = self.client.graph(query, ids)
        except Exception as exc:
            return [Check("Live check", FAIL, f"could not list apps: {redact(str(exc))[:200]}")]
        if not rows:
            return [Check("Live check", WARN,
                          f"no app named {wanted!r} found" if wanted else "no container apps visible")]
        app_id = rows[0]["id"]
        out = [Check("Live target", INFO,
                     f"{app_id.rsplit('/', 1)[-1]} (read-only: GET requests only, no values kept)")]
        mock = MockAzure(azure_nulls=False)
        mock_id = mock.rows[0]["id"]
        mock_revs = mock.revisions(mock_id)
        mock_sigs = {
            "app": shapes.signature(mock.app(mock_id)),
            "revisions": shapes.signature(mock_revs),
            "replicas": shapes.signature(mock.replicas(mock_id, mock_revs[0]["name"])),
            "detectors": shapes.signature(mock.diagnostic_detectors(mock_id, 3)),
            "metrics": shapes.signature(mock.metrics(mock_id)),
            "activity": shapes.signature(mock.activity(mock_id)),
        }
        real_sigs: dict[str, dict] = {}

        def probe(name: str, call) -> None:
            try:
                document = call()
            except Exception as exc:
                out.append(Check(f"Live {name}", WARN, f"could not read: {redact(str(exc))[:180]}",
                                 "Reader (and Monitoring Reader for metrics) is needed; the app works without it."))
                return
            if isinstance(document, list) and not document:
                out.append(Check(f"Live {name}", INFO, "answered with an empty list: nothing to compare for this app"))
                return document
            sig = shapes.signature(document)
            real_sigs[name] = sig
            null_paths = shapes.nulls(sig)
            note = f"{len(sig)} fields"
            if null_paths:
                note += f", {len(null_paths)} sent as null (e.g. {', '.join(null_paths[:3])})"
            out.append(Check(f"Live {name}", PASS, note))
            return document

        probe("app", lambda: self.client.app(app_id))
        revisions = probe("revisions", lambda: self.client.revisions(app_id)) or []
        active = next((r for r in revisions if (r.get("properties") or {}).get("active")), None)
        if active:
            probe("replicas", lambda: self.client.replicas(app_id, active["name"]))
        else:
            out.append(Check("Live replicas", SKIP, "no active revision to read replicas from"))
        probe("detectors", lambda: self.client.diagnostic_detectors(app_id, 3))
        probe("metrics", lambda: self.client.metrics(app_id))
        probe("activity", lambda: self.client.activity(app_id, 30, 1))
        found = []
        for name, sig in real_sigs.items():
            found += [f"{name}: {gap}" for gap in shapes.gaps(sig, mock_sigs.get(name, {}))]
        if found:
            out.append(Check("Mock vs Azure", INFO, f"{len(found)} difference{'s' if len(found) != 1 else ''}: "
                             + "; ".join(found[:4]) + (" ..." if len(found) > 4 else ""),
                             "Not a problem for you: send the file from --shapes so the demo data can be matched."))
        else:
            out.append(Check("Mock vs Azure", PASS, "the demo data has every field and type this app sent"))
        if self.shapes_file:
            try:
                with open(self.shapes_file, "w", encoding="utf-8") as fh:
                    json.dump({"acapilot": __version__, "shapes": real_sigs}, fh, indent=1, sort_keys=True)
                out.append(Check("Shapes file", INFO, f"written to {self.shapes_file} (field names and types only)"))
            except OSError as exc:
                out.append(Check("Shapes file", WARN, f"could not write {self.shapes_file}: {exc}"))
        return out

    def check_container_apps(self) -> Check | None:
        if not self.client or not self.subscriptions:
            return None
        ids = [s["subscriptionId"] for s in self.subscriptions if s.get("subscriptionId")]
        try:
            rows = self.client.graph(GRAPH_COUNT, ids)
        except Exception as exc:
            return Check("Container apps", FAIL, f"Resource Graph query failed: {redact(str(exc))[:200]}",
                         "You need the Reader role on the subscriptions or resource groups.")
        count = int((rows[0] if rows else {}).get("apps", 0) or 0)
        if not count:
            return Check("Container apps", WARN, "no container apps visible",
                         "Check you have Reader on the resource groups that hold the apps.")
        return Check("Container apps", PASS, f"{count} container app{'s' if count != 1 else ''} visible")

    def check_log_host(self) -> Check | None:
        if not self.client or not self.subscriptions:
            return None
        ids = [s["subscriptionId"] for s in self.subscriptions if s.get("subscriptionId")]
        rows = self.client.graph(GRAPH_LOG_ENDPOINT, ids)
        endpoint = (rows[0] if rows else {}).get("endpoint")
        if not endpoint:
            return Check("ACA log host", INFO, "no event-stream endpoint was returned for the visible apps")
        probe = getattr(self.client, "probe_https", None)
        if not probe:
            return Check("ACA log host", INFO, "TLS probe is unavailable for this Azure client")
        try:
            probe(endpoint)
        except Exception as exc:
            text = redact(str(exc))
            if "certificate" in text.lower() or "ssl" in text.lower():
                return Check("ACA log host", FAIL, f"verified TLS handshake failed: {text[:180]}",
                             TLS_FIX)
            return Check("ACA log host", WARN, f"TLS probe failed: {text[:180]}",
                         "Check VPN/proxy connectivity, then retry `acapilot doctor`.")
        return Check("ACA log host", PASS, "verified TLS handshake succeeded")

    def check_log_token(self) -> Check | None:
        if not self.client or not self.subscriptions:
            return None
        token_check = getattr(self.client, "log_token_check", None)
        if not token_check:
            return None
        ids = [s["subscriptionId"] for s in self.subscriptions if s.get("subscriptionId")]
        rows = self.client.graph(GRAPH_FIRST_APP, ids)
        app_id = (rows[0] if rows else {}).get("id")
        if not app_id:
            return None
        problem = redact(str(token_check(app_id) or ""))
        if not problem:
            return Check("Log stream token", PASS, "Azure issued a log stream token for the first app")
        fix = ("Azure sometimes returns 409 ErrorGeneratingAuthToken for apps without a running replica. "
               "acapilot falls back to Log Analytics, then the az CLI.")
        if "certificate" in problem.lower() or "ssl" in problem.lower():
            fix = TLS_FIX
        return Check("Log stream token", WARN, problem[:200], fix)

    def check_chocolatey(self) -> Check | None:
        if self.system != "Windows":
            return Check("Chocolatey", SKIP, "Windows only (upgrades with U)")
        choco = self.which("choco")
        if not choco:
            return Check("Chocolatey", WARN, "choco not found; U cannot upgrade acapilot",
                         "Install Chocolatey (https://chocolatey.org/install) and run install.ps1 again, "
                         "or upgrade a portable copy with install.ps1 from each new release zip.")
        how = "this copy was installed by Chocolatey" if updates.installed_via_choco() else \
            "this copy is not the Chocolatey-installed one (U copies the command instead)"
        return Check("Chocolatey", PASS, f"{choco} · {how}")

    def check_update_source(self) -> Check | None:
        if self.system != "Windows" or not self.which("choco"):
            return None
        source = self.cfg.update_source
        if source and re.match(r"^([a-zA-Z]:\\|\\\\)", source) and not os.path.isdir(source):
            # acapilot works without its update feed, so this is a warning, not a failure (it must not exit with 1)
            return Check("Update source", WARN, f"folder {source} does not exist or is not reachable",
                         "Check the path (and VPN for a network share), or run install.ps1 again. "
                         "Updates are unavailable until then; everything else works.")
        result = updates.lookup(source, which=self.which, run=self.run_process)
        where = updates.describe_source(source)
        if result.error:
            return Check("Update source", WARN, f"{where}: {result.error}", "Run install.ps1 to set it up again.")
        if not result.latest:
            return Check("Update source", WARN, f"no acapilot package in {where}",
                         "Put the acapilot .nupkg from the release zip there, or run install.ps1.")
        if updates.should_offer(result.latest, __version__):
            return Check("Update source", INFO, f"{where} has {result.latest} (you have {__version__})",
                         "Press U in acapilot to upgrade.")
        return Check("Update source", PASS, f"{where} · newest {result.latest}, you are up to date")

    def _acl_lines(self, folder: str) -> list[str]:
        """'SID|rights|Allow' per access rule of a folder (PowerShell; the path goes through the environment)."""
        script = ("$a = Get-Acl -LiteralPath $env:ACAPILOT_ACL_PATH; foreach ($r in $a.Access) { "
                  "try { $sid = $r.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } "
                  "catch { $sid = [string]$r.IdentityReference }; "
                  "'{0}|{1}|{2}' -f $sid, [int64][int]$r.FileSystemRights, $r.AccessControlType }")
        result = self.run_process(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                                  stdin=subprocess.DEVNULL, env={**os.environ, "ACAPILOT_ACL_PATH": folder},
                                  **_quiet())
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "Get-Acl failed").strip()[:200])
        return [line for line in (result.stdout or "").splitlines() if line.strip()]

    def _install_folders(self) -> list[tuple[str, str]]:
        """(label, folder) for the folders an administrator may run code from: the acapilot program folder and
        the Chocolatey update folder (a priority-1 package source)."""
        folders: list[tuple[str, str]] = []
        exe = sys.executable if getattr(sys, "frozen", False) else (self.which("acapilot") or "")
        if exe:
            folders.append(("program folder", os.path.dirname(os.path.abspath(exe))))
        source = self.cfg.update_source or ""
        if re.match(r"^([a-zA-Z]:\\|\\\\)", source) and os.path.isdir(source):
            folders.append(("update folder", source))
        return folders

    def check_folder_permissions(self) -> Check | None:
        if self.system != "Windows":
            return None
        risky, checked = [], 0
        for label, folder in self._install_folders():
            if folder.lower().startswith(os.path.expandvars("%LOCALAPPDATA%").lower()):
                continue   # a per-user (portable) install: only that user and admins can write there anyway
            groups = writable_by_others(self._acl_lines(folder))
            checked += 1
            if groups:
                risky.append(f"{label} {folder} ({', '.join(groups)})")
        if not checked:
            return None
        if risky:
            return Check("Folder permissions", WARN, "other users can write to: " + "; ".join(risky),
                         "An administrator should restrict it: icacls \"<folder>\" /inheritance:r /grant:r "
                         "*S-1-5-32-544:(OI)(CI)F *S-1-5-18:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX  "
                         "(install.ps1 does this for new folders; see SECURITY.md).")
        return Check("Folder permissions", PASS, "only administrators can change the acapilot and update folders")

    def check_terminal(self) -> Check | None:
        if self.system != "Windows":
            return None
        if self.env.get("WT_SESSION"):
            return Check("Terminal", PASS, "Windows Terminal")
        return Check("Terminal", INFO, "not Windows Terminal",
                     "Windows Terminal shows colours, symbols and new-tab shells best.")

    def check_crash_logs(self) -> Check | None:
        folder = crash_dir()
        logs = sorted(folder.glob("crash-*.log")) if folder.is_dir() else []
        if not logs:
            return None
        return Check("Crash logs", INFO, f"{len(logs)} in {folder}, newest {logs[-1].name}",
                     "Attach the newest one to an issue if the problem is still there.")


# ---- output ------------------------------------------------------------------------------------------------
MARK = {PASS: ("✔", "PASS", "bold green"), WARN: ("▲", "WARN", "bold yellow"), FAIL: ("✖", "FAIL", "bold red"),
        INFO: ("•", "INFO", "cyan"), SKIP: ("-", "SKIP", "dim")}


def summary(results: list[Check]) -> str:
    count = {k: sum(1 for c in results if c.status == k) for k in (PASS, WARN, FAIL)}
    if count[FAIL]:
        head = f"{count[FAIL]} problem{'s' if count[FAIL] != 1 else ''} to fix"
    elif count[WARN]:
        head = "acapilot will work, with warnings"
    else:
        head = "Everything acapilot needs is in place"
    return f"{head}  ({count[PASS]} passed, {count[WARN]} warning{'s' if count[WARN] != 1 else ''}, " \
           f"{count[FAIL]} failed)"


def report_text(results: list[Check]) -> str:
    lines = [f"acapilot doctor ({__version__})"]
    for c in results:
        lines.append(f"[{MARK[c.status][1]}] {c.name}: {c.detail}")
        if c.fix and c.status in (WARN, FAIL, INFO):
            lines.append(f"       fix: {c.fix}")
    lines.append(summary(results))
    return "\n".join(lines) + "\n"


def run(cfg: config_mod.Config, config_path: str | None = None, make_client: Callable | None = None,
        console=None, **live_options) -> int:
    """Print each check as it finishes; exit code 1 when something failed."""
    from rich.console import Console
    from rich.text import Text
    console = console or Console(highlight=False)
    console.print(Text(f"acapilot doctor · {__version__}", style="bold"))
    results = []
    from rich.table import Table
    for check in Doctor(cfg, config_path, make_client=make_client, **live_options).checks():
        results.append(check)
        mark, label, style = MARK[check.status]
        mark = glyphs.text(mark)
        row = Table.grid(padding=(0, 1))
        row.add_column(width=7, no_wrap=True)
        row.add_column(width=24, no_wrap=True)
        row.add_column(ratio=1)
        body = Text(check.detail)
        if check.fix and check.status in (WARN, FAIL, INFO):
            body.append(f"\n→ {check.fix}", style="yellow" if check.status != INFO else "dim")
        row.add_row(Text(f"{mark} {label}", style=style), Text(check.name, style="bold"), body)
        console.print(row)
    failed = any(c.status == FAIL for c in results)
    console.print()
    console.print(Text(summary(results), style="bold red" if failed else "bold green"))
    return 1 if failed else 0


# Groups that any signed-in person belongs to. If they can write where acapilot (or its Chocolatey source) lives, a
# standard user could plant a file that an administrator later runs.
BROAD_GROUPS = {"S-1-1-0": "Everyone", "S-1-5-11": "Authenticated Users", "S-1-5-32-545": "Users",
                "S-1-5-4": "Interactive"}
# Write-type bits of a Windows access mask: write/append data, delete child, delete, change permissions or owner,
# generic write, generic all.
WRITE_BITS = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x40000000 | 0x10000000


def writable_by_others(acl_lines: list[str]) -> list[str]:
    """Names of broad groups (Everyone, Users, Authenticated Users, Domain Users...) with a write-type Allow rule,
    from 'SID|rights|Allow' lines. Deny rules are ignored, so this can over-warn but never under-warn."""
    found: list[str] = []
    for line in acl_lines:
        parts = line.strip().split("|")
        if len(parts) != 3 or parts[2].strip().lower() != "allow":
            continue
        sid, rights = parts[0].strip(), parts[1].strip()
        name = BROAD_GROUPS.get(sid) or ("Domain Users" if re.fullmatch(r"S-1-5-21-[\d-]+-513", sid) else "")
        try:
            mask = int(rights) & 0xFFFFFFFF
        except ValueError:
            continue
        if name and mask & WRITE_BITS and name not in found:
            found.append(name)
    return found
