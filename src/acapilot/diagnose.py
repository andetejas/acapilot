"""Why is this app failing? Turn revision, replica and system-event data into plain-language findings.

This module is pure: it never calls Azure. The UI collects the data (see ui/diagnose.py) and hands it to
`analyze`, which returns findings ordered from most to least severe. Each finding says what is wrong,
shows the evidence it is based on, and suggests what to try next.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from . import evidence as ev
from .imagepin import LABELS as PIN_LABELS
from .imagepin import unpinned
from .masking import redact
from .models import AppInfo
from .util import _p

CRITICAL, WARNING, INFO, OK = "critical", "warning", "info", "ok"
RANK = {CRITICAL: 0, WARNING: 1, INFO: 2, OK: 3}
HIGH, MEDIUM, LOW = "high", "medium", "low"
# Findings read straight from Azure's state or configuration: the strongest evidence there is.
STATE_CATEGORIES = {"provisioning", "stopped", "rev-fail", "restarts", "not-ready", "unhealthy", "idle", "probe-port"}


@dataclass
class Finding:
    severity: str
    title: str
    detail: str = ""
    evidence: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    target: tuple[str, str, str] | None = None  # (revision, replica, container) worth opening logs for
    category: str = ""
    confidence: str = ""                         # high / medium / low, set by analyze()
    signals: set = field(default_factory=set)    # kinds of evidence behind it: state, event, log


@dataclass
class Category:
    key: str
    pattern: re.Pattern
    severity: str
    title: str


# Order matters: the first match wins, so specific causes come before generic ones.
CATEGORIES = [
    Category("image", re.compile(
        r"ImagePull|ErrImagePull|failed to pull|pull access denied|manifest unknown|manifest .* not found|"
        r"unauthorized: authentication required|failed to resolve reference|image .* not found", re.I),
        CRITICAL, "The container image cannot be pulled"),
    Category("memory", re.compile(r"OOMKilled|out of memory|OutOfMemory|exit code:? '?137'?|memory limit", re.I),
             CRITICAL, "The container ran out of memory"),
    Category("secret", re.compile(
        r"(secret|key ?vault).{0,120}(fail|error|denied|forbidden|not found|unable)|"
        r"(fail|error|denied|forbidden|unable).{0,120}(secret|key ?vault)", re.I),
        CRITICAL, "A secret could not be loaded"),
    Category("port", re.compile(r"connection refused|connect: connection refused|not listening|"
                                r"no process listening|target ?port|listening port", re.I),
             CRITICAL, "The app is not listening on the expected port"),
    Category("probe", re.compile(r"probe(s)? (of \S+ )?fail|ProbeFailed|(liveness|readiness|startup) probe",
                                 re.I),
             WARNING, "A health probe is failing"),
    Category("crash", re.compile(r"CrashLoopBackOff|Back-?off restarting|ContainerCrashing|ContainerTerminated|"
                                 r"terminated|exit(ed)? (with )?code|exit code", re.I),
             CRITICAL, "The container keeps crashing"),
    Category("capacity", re.compile(r"insufficient|quota|capacity|no nodes available", re.I),
             WARNING, "Not enough capacity or quota to run replicas"),
]

_EXIT_CODE = re.compile(r"exit(?:ed)? (?:with )?code:? '?(\d+)'?", re.I)
_WARNING_EVENT = re.compile(r"\b(warning|error|fail(ed|ure)?|back-?off|unhealthy)\b", re.I)


def classify(text: str) -> Category | None:
    for category in CATEGORIES:
        if category.pattern.search(text or ""):
            return category
    return None


def parse_event(line: str) -> tuple[str, str]:
    """System event line -> (display text, event type). Accepts the JSON the stream sends, or plain text."""
    raw = (line or "").strip()
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            reason = str(obj.get("Reason") or obj.get("reason") or "")
            msg = str(obj.get("Msg") or obj.get("msg") or obj.get("Message") or obj.get("Log") or "")
            replica = str(obj.get("ReplicaName") or "")
            text = ": ".join(x for x in (reason, msg) if x) or raw
            if replica:
                text += f"  [{replica}]"
            return text, str(obj.get("Type") or obj.get("type") or "")
    return raw, ""


def _clip(text: str, width: int = 200) -> str:
    """One line of evidence: whitespace folded, secrets masked (logs can print connection strings), clipped."""
    text = redact(" ".join(str(text).split()))
    return text if len(text) <= width else text[: width - 1] + "…"


def _template(app_json: dict, revisions: list, revision_name: str) -> dict:
    rev = next((r for r in revisions if r.get("name") == revision_name), None)
    return (_p(rev, "template") if rev else None) or _p(app_json, "template") or {}


def _memory_hint(template: dict) -> str:
    sizes = [f"{c.get('name')}: {(c.get('resources') or {}).get('memory', '?')}"
             for c in template.get("containers") or []]
    return ("Current memory: " + ", ".join(sizes) + ". " if sizes else "") + \
        "Raise the memory (CPU and memory go up together in Container Apps) or look for a memory leak."


def _hints(key: str, app_json: dict, template: dict) -> list[str]:
    conf = _p(app_json, "configuration") or {}
    registries = ", ".join(f"{r.get('server')} (via {r.get('identity') or r.get('username') or '?'})"
                           for r in conf.get("registries") or []) or "none configured"
    port = (conf.get("ingress") or {}).get("targetPort")
    return {
        "image": ["Check that the image tag exists in the registry.",
                  f"Check the pull identity has the AcrPull role. Registries: {registries}."],
        "memory": [_memory_hint(template)],
        "secret": ["Check the app's managed identity can read the Key Vault secret "
                   "(role 'Key Vault Secrets User') and that the secret URL is right (describe → Secrets)."],
        "port": [f"Make sure the app listens on {port or 'the ingress target port'} and on 0.0.0.0, "
                 "not only localhost.",
                 "If it starts slowly, add a startup probe or raise initialDelaySeconds."],
        "probe": ["Compare the probe path and port with what the app serves (describe → Containers).",
                  "A slow start often looks like a failing probe: add a startup probe."],
        "crash": ["Press l to read the container output just before it stopped.",
                  "Exit code 1 is usually an application error at start-up, such as missing configuration."],
        "capacity": ["Check the environment's workload profile and your subscription's Container Apps quota."],
    }.get(key, [])


def _probe_port_mismatch(app_json: dict, template: dict) -> Finding | None:
    ingress = (_p(app_json, "configuration") or {}).get("ingress") or {}
    target = ingress.get("targetPort")
    if not target:
        return None
    for container in template.get("containers") or []:
        for probe in container.get("probes") or []:
            port = (probe.get("httpGet") or probe.get("tcpSocket") or {}).get("port")
            if port and str(port) != str(target):
                return Finding(
                    WARNING, f"{probe.get('type', 'Health')} probe checks a different port than ingress",
                    f"Container '{container.get('name')}' is probed on port {port}, "
                    f"but ingress sends traffic to port {target}.",
                    hints=["This is fine only if the app really serves both ports. Otherwise align them."],
                    category="probe-port")
    return None


def _confidence(f: Finding, window: ev.Window | None) -> str:
    """How much to trust a finding: Azure state beats Azure events, which beat the app's own log lines.

    Log lines only count for more than LOW when the window read is large enough and has timestamps.
    """
    if f.severity == OK or f.category in ("", "ok"):
        return ""
    if f.category in STATE_CATEGORIES or "state" in f.signals or len(f.signals) >= 2:
        return HIGH
    if f.category == "events":
        return LOW
    if "event" in f.signals:
        return MEDIUM
    if "log" in f.signals or f.category == "console":
        return MEDIUM if window and window.strong else LOW
    return MEDIUM


def analyze(app: AppInfo, app_json: dict | None, revisions: list, replicas: dict[str, list],
            system_lines: list[str] | None = None, console_lines: list[str] | None = None,
            errors: list[str] | None = None, log_window: ev.Window | None = None,
            error_groups: list[ev.ErrorGroup] | None = None) -> list[Finding]:
    """Findings for one app, most severe first. Always returns at least one finding.

    With error_groups (from all replicas) the container-output finding shows counts and the window they were
    counted in, and only says errors started after the latest deployment when the window proves it.
    """
    app_json = app_json or {}
    props = app_json.get("properties") or {}
    findings: list[Finding] = []
    by_category: dict[str, Finding] = {}
    primary = app.primary_revision()
    template = _template(app_json, revisions, primary)

    def add_evidence(text: str, source: str, target=None) -> bool:
        """Attach text to the finding for its category, creating it when needed. True if classified."""
        category = classify(text)
        if not category:
            return False
        # A line in the app's own output is weaker evidence than Azure's state or events: cap it at WARNING.
        severity = WARNING if source == "log" and category.severity == CRITICAL else category.severity
        finding = by_category.get(category.key)
        if finding is None:
            finding = Finding(severity, category.title, hints=_hints(category.key, app_json, template),
                              target=target, category=category.key)
            by_category[category.key] = finding
            findings.append(finding)
        elif RANK[severity] < RANK[finding.severity]:
            finding.severity = severity
        finding.signals.add("log" if source == "log" else "event" if source == "event" else "state")
        line = f"{source}: {_clip(text)}"
        if line not in finding.evidence and len(finding.evidence) < 5:
            finding.evidence.append(line)
        if target and not finding.target:
            finding.target = target
        return True

    for error in errors or []:
        findings.append(Finding(WARNING, "Some data could not be read", _clip(error, 300),
                                hints=["You may need the Reader role on this app, or Azure was busy. "
                                       "Press r to try again."]))

    prov = str(props.get("provisioningState") or app.prov or "")
    running = str(props.get("runningStatus") or app.running or "")
    latest = str(props.get("latestRevisionName") or app.latest or "")
    ready = str(props.get("latestReadyRevisionName") or app.ready or "")

    if prov.lower() == "failed":
        findings.append(Finding(CRITICAL, "The last deployment failed",
                                "Azure could not apply the latest change to this app (provisioning state Failed).",
                                hints=["The details below usually name the cause. After fixing it, deploy again."],
                                category="provisioning"))
    if running.lower() == "stopped":
        findings.append(Finding(WARNING, "The app is stopped", "It will not run replicas until it is started.",
                                hints=["Start it with:  az containerapp start -n "
                                       f"{app.name} -g {app.rg}"], category="stopped"))
    if latest and ready and latest != ready:
        findings.append(Finding(CRITICAL, f"The newest revision {latest} never became ready",
                                f"Traffic is still served by {ready}. The findings below explain why the new "
                                "revision failed.",
                                hints=["In the app screen press a to show inactive revisions, then l on "
                                       f"{latest} to read its logs."], category="rev-fail"))

    # Revision-level messages from Azure (provisioning errors, running state details).
    for rev in revisions:
        name = rev.get("name", "")
        for key in ("provisioningError", "runningStateDetails"):
            text = str(_p(rev, key) or "")
            if text and not add_evidence(text, f"revision {name}", (name, "", "")):
                if key == "provisioningError" and (name == latest or _p(rev, "active")):
                    findings.append(Finding(CRITICAL, f"Revision {name} failed to provision", _clip(text, 300),
                                            category="provisioning"))

    # Replica and container state.
    unhealthy = [r.get("name") for r in revisions if _p(r, "active") and _p(r, "healthState") == "Unhealthy"]
    for rev_name, reps in replicas.items():
        for rep in reps or []:
            rep_name = rep.get("name", "")
            for c in _p(rep, "containers") or []:
                cname = c.get("name", "")
                target = (rev_name, rep_name, cname)
                details = str(c.get("runningStateDetails") or "")
                if details:
                    add_evidence(details, f"container {cname}", target)
                restarts = int(c.get("restartCount") or 0)
                if restarts:
                    code = _EXIT_CODE.search(details)
                    healthy = app.status in ("UP", "IDLE")
                    findings.append(Finding(
                        CRITICAL if restarts >= 3 else INFO if healthy else WARNING,
                        f"Container {cname} restarted {restarts} time{'s' if restarts != 1 else ''}",
                        f"Replica {rep_name} of revision {rev_name}"
                        + (f", last exit code {code.group(1)}" if code else "") + ".",
                        hints=["Press l to read its logs; the lines before a restart usually show the cause."],
                        target=target, category="restarts"))
                if c.get("ready") is False and str(c.get("runningState") or "").lower() == "running":
                    findings.append(Finding(WARNING, f"Container {cname} is running but not ready",
                                            f"Replica {rep_name}: its readiness probe is not passing yet, "
                                            "so it gets no traffic.", target=target, category="not-ready"))

    # System events from Azure (scheduling, image pulls, probes, crashes).
    other_warnings: list[str] = []
    for line in system_lines or []:
        text, kind = parse_event(line)
        if not add_evidence(text, "event") and (kind.lower() == "warning" or _WARNING_EVENT.search(text)):
            if len(other_warnings) < 5 and _clip(text) not in other_warnings:
                other_warnings.append(_clip(text))
    if other_warnings:
        findings.append(Finding(INFO, "Other warning events", "Azure reported these events recently.",
                                evidence=other_warnings, category="events"))

    # Error lines from the container's own output.
    if error_groups is not None:
        for group in error_groups:
            add_evidence(group.sample, "log")
        if error_groups:
            findings.append(_console_finding(app, revisions, error_groups, log_window))
    else:
        errors_out = [_clip(x) for x in console_lines or [] if x.strip()]
        for text in errors_out:
            add_evidence(text, "log")
        if errors_out:
            findings.append(Finding(WARNING if app.status not in ("UP", "IDLE") else INFO,
                                    "Recent errors in the container output", evidence=errors_out[-6:],
                                    hints=["Press l to follow the live log."], category="console"))

    if mismatch := _probe_port_mismatch(app_json, template):
        findings.append(mismatch)
    if unhealthy and not any(f.category in ("probe", "port") for f in findings):
        has_probes = any(c.get("probes") for c in template.get("containers") or [])
        findings.append(Finding(WARNING, f"Revision {', '.join(unhealthy)} reports Unhealthy",
                                "Azure marks a revision Unhealthy when its replicas fail health checks."
                                + ("" if has_probes else " No probes are configured, so Azure's defaults apply."),
                                hints=["Check the probe settings in describe → Containers."], category="unhealthy"))

    images = [c.get("image") for c in (template.get("containers") or []) + (template.get("initContainers") or [])]
    if loose := unpinned(images or [app.image]):
        findings.append(Finding(INFO, "Image is not pinned",
                                "The code can change without a deployment: a restart, scale-out or new revision may "
                                "pull a different image than the one that was tested.",
                                evidence=[f"config: {_clip(image)} {PIN_LABELS[issue]}" for image, issue in loose],
                                hints=["Deploy with an explicit version tag (repo:1.4.2) or a digest "
                                       "(repo@sha256:...)."], category="image-pin"))

    scale = template.get("scale") or {}
    if app.status == "IDLE" and not scale.get("minReplicas"):
        findings.append(Finding(INFO, "Scaled to zero",
                                "minReplicas is 0, so the app runs no replicas while idle. This is normal; "
                                "the first request after a quiet period is slower (cold start).",
                                category="idle"))

    if not any(f.severity in (CRITICAL, WARNING) for f in findings):
        findings.append(Finding(OK, "No problems found",
                                f"Status {app.status}; {app.replicas or 0} replica(s) running on {primary or '-'}.",
                                category="ok"))
    for f in findings:
        f.confidence = _confidence(f, log_window)
    findings.sort(key=lambda f: RANK.get(f.severity, 9))
    return findings


def _console_finding(app: AppInfo, revisions: list, groups: list[ev.ErrorGroup],
                     window: ev.Window | None) -> Finding:
    """Grouped errors from all replicas, with the window they were counted in and, when provable, whether they
    started after the latest deployment."""
    total = sum(g.count for g in groups)
    detail = f"{total} error line{'s' if total != 1 else ''} in the {window.describe() if window else 'lines read'}."
    if window and window.session_since:
        detail += f" History collected in memory since {ev.ist(window.session_since)} IST."
    name, deployed_at = ev.newest_revision(revisions)
    if deployed_at:
        when = f"revision {name} was created ({ev.ist(deployed_at)} IST)"
        started = ev.after_deployment(groups[0], deployed_at)
        if started is True:
            detail += f" The most frequent error first appears after {when}."
        elif started is False:
            detail += f" The most frequent error was already happening before {when}."
        else:
            detail += (f" The window starts after {when}, so it cannot show whether these errors started with "
                       "that deployment." if groups[0].first else "")
    return Finding(WARNING if app.status not in ("UP", "IDLE") else INFO, "Recent errors in the container output",
                   detail, evidence=[g.describe() for g in groups[:6]],
                   hints=["Press l to follow the live log. Counts cover only the window above, not all history."],
                   category="console", signals={"log"})


def report_text(app: AppInfo, findings: list[Finding]) -> str:
    """Plain-text report for copying into a ticket or chat."""
    lines = [f"acapilot diagnosis: {app.name} ({app.env}) status {app.status}", ""]
    for f in findings:
        lines.append(f"[{f.severity.upper()}{' · confidence ' + f.confidence.upper() if f.confidence else ''}]"
                     f" {f.title}")
        if f.detail:
            lines.append(f"  {f.detail}")
        lines.extend(f"  - {e}" for e in f.evidence)
        lines.extend(f"  > {h}" for h in f.hints)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
