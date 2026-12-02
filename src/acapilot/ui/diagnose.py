"""Diagnose screen: why is this app failing, in plain language, with evidence and next steps."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, VerticalScroll
from textual.widgets import Static

from .. import ai as ai_mod
from .. import detectors as dt
from .. import evidence as ev
from .. import masking
from ..branding import C_ALERT, C_KEY, C_LABEL, C_MUTED, C_OK, C_SCOPE, C_WARN
from ..constants import STYLE
from ..diagnose import CRITICAL, HIGH, INFO, LOW, OK, WARNING, Finding, analyze, report_text
from ..logs import LogStyler
from ..models import AppInfo
from ..util import _p
from .chrome import K9sScreen
from .logs import LogScreen
from .modals import ConfirmScreen

BADGE = {CRITICAL: ("CRITICAL", f"bold black on {C_ALERT}"), WARNING: ("WARNING", f"bold black on {C_WARN}"),
         INFO: ("INFO", f"bold black on {C_KEY}"), OK: ("OK", f"bold black on {C_OK}")}


def error_lines(raw_lines: list[str], limit: int = 8) -> list[str]:
    """Keep the error lines (and the stack frames that follow them) from raw container output."""
    styler, kept = LogStyler(), []
    for raw in raw_lines:
        text, level = styler.style(raw)
        if level == "error" and text.plain.strip():
            kept.append(text.plain)
    return kept[-limit:]


DETECTOR_STYLE = {dt.CRITICAL: C_ALERT, dt.WARNING: C_WARN, dt.INFO: C_KEY, dt.OK: C_OK, dt.UNKNOWN: C_MUTED}


def read_detectors(az, app_id: str) -> list[dt.Detector]:
    """Azure's own detectors for one app, parsed and sorted worst first. Raises AzureError with a plain reason."""
    return dt.sort_detectors([dt.parse_detector(doc) for doc in az.diagnostic_detectors(app_id)])


def detector_text(detectors: list[dt.Detector] | None, error: str = "") -> Text:
    """The "Azure diagnostics" section; empty while still loading."""
    t = Text()
    if detectors is None and not error:
        return t
    t.append("Azure diagnostics\n", style=f"bold {C_LABEL}")
    if error:
        t.append(f"   Azure diagnostics unavailable: {error}\n", style="dim")
        return t
    if not detectors:
        t.append("   Azure reported no detectors for this app.\n", style="dim")
    for d in detectors or []:
        color = DETECTOR_STYLE.get(d.status, C_MUTED)
        t.append(f" {dt.SYMBOL.get(d.status, '○')} ", style=f"bold {color}")
        t.append(d.name, style="bold")
        if d.summary:
            t.append(f"   {d.summary}", style=color if d.status in (dt.CRITICAL, dt.WARNING) else "dim")
        t.append("\n")
    return t


MAX_LOG_REPLICAS = 6   # containers read per investigation; the most suspicious first
POLL_SECONDS = 45      # while the screen is open, read the log tails again and merge them into the session buffer


def log_targets(replicas: dict[str, list], limit: int = MAX_LOG_REPLICAS) -> list[tuple[str, str, str, str]]:
    """(revision, replica, container, logStreamEndpoint) to read, restarted and not-ready containers first."""
    found = [(int(c.get("restartCount") or 0), c.get("ready") is not False, rev, rep.get("name", ""),
              c.get("name", ""), c.get("logStreamEndpoint") or "")
             for rev, reps in replicas.items() for rep in reps or [] for c in _p(rep, "containers") or []]
    found.sort(key=lambda x: (-x[0], x[1]))
    return [(rev, rep, cname, endpoint) for _, _, rev, rep, cname, endpoint in found[:limit]]


def read_logs(az, app: AppInfo, targets: list, buffer: ev.SessionBuffer) -> tuple[ev.Window, list, list[str]]:
    """Read the tails of all targets in parallel, merge them into the session buffer (memory only) and group the
    errors. Returns (window, error groups, problems)."""
    problems: list[str] = []
    if targets:
        tails, errors = az.log_tails(app, targets)
        for (_rev, rep, cname), lines in tails.items():
            buffer.add(f"{rep}/{cname}" if cname else rep, lines)
        if errors and len(errors) == len(targets):
            problems.append("container output: " + next(iter(errors.values())))
        buffer.rounds += 1
    lines = buffer.lines()
    window = ev.window_of(lines, buffer.since if buffer.rounds > 1 else None)
    return window, ev.group_errors(lines, window), problems


def collect(az, app: AppInfo, buffer: ev.SessionBuffer | None = None) -> dict:
    """Everything analyze() needs. Each part is optional: a failure is recorded, never raised."""
    errors: list[str] = []
    buffer = buffer if buffer is not None else ev.SessionBuffer()
    try:
        app_json = az.app(app.id)
    except Exception as exc:
        app_json = {}
        errors.append(f"app configuration: {exc}")
    try:
        revisions = az.revisions(app.id)
        app.apply_revisions(revisions)
    except Exception as exc:
        revisions = list(app.revisions)
        errors.append(f"revisions: {exc}")

    wanted = [r["name"] for r in revisions if _p(r, "active")]
    if app.latest and app.latest not in wanted:
        wanted.append(app.latest)  # the revision that failed to become ready
    wanted = wanted[:4]

    def replicas_for(name: str):
        try:
            return name, az.replicas(app.id, name)
        except Exception:
            return name, []  # an inactive or never-started revision has no replicas; that is not an error

    def system():
        try:
            return az.recent_logs(app, "system", tail=100)
        except Exception as exc:
            errors.append(f"system events: {exc}")
            return []

    with ThreadPoolExecutor(max_workers=4) as pool:
        events_job = pool.submit(system)
        replicas = dict(pool.map(replicas_for, wanted))
        system_lines = events_job.result()

    # Container output from all replicas (up to MAX_LOG_REPLICAS), read in parallel.
    targets = log_targets(replicas)
    try:
        window, groups, problems = read_logs(az, app, targets, buffer)
        errors.extend(problems)
    except Exception as exc:
        window, groups = ev.window_of([]), []
        errors.append(f"container output: {exc}")
    target = targets[0][:3] if targets else None
    return {"app_json": app_json, "revisions": revisions, "replicas": replicas, "system_lines": system_lines,
            "errors": errors, "log_window": window, "error_groups": groups, "console_target": target,
            "log_targets": targets}


class DiagnoseScreen(K9sScreen):
    AUTO_FOCUS = "#diag-scroll"
    HINTS = (("l", "Logs of culprit"), ("A", "AI explain"), ("y", "Copy report"),
             ("r", "Re-check"), ("esc", "Back"))
    HELP_SECTION = "Why failing?"
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("l", "logs", "Logs"),
        Binding("A", "ai_explain", "AI explanation"),
        Binding("y", "copy_report", "Copy report"),
        Binding("r", "reload", "Re-check"),
    ]

    def __init__(self, target: AppInfo) -> None:
        super().__init__()
        self.target = target
        self.findings: list[Finding] = []
        self.checked = ""
        self.ai_result: ai_mod.Diagnosis | None = None
        self.ai_error = ""
        self.ai_loading = False
        self._base: dict | None = None      # Azure state from the last full check, reused by log polls
        self._targets: list = []
        self.detectors: list[dt.Detector] | None = None   # Azure's own diagnostics; None until read
        self.detector_error = ""

    @property
    def CRUMBS(self):
        return ["apps", self.target.env, self.target.name, "why"]

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        with Container(id="frame"):
            with VerticalScroll(id="diag-scroll"):
                yield Static(id="diag")
        yield from self.footer()

    def on_mount(self) -> None:
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
        self.set_frame("why", self.target.name)
        self._message("reading... revisions, replicas, system events and container output (esc cancels)")
        self.load()
        self.load_detectors()
        self.set_interval(POLL_SECONDS, self._poll)

    @property
    def buffer(self) -> ev.SessionBuffer:
        store = getattr(self.app, "log_buffers", None)
        if store is None:
            store = self.app.log_buffers = {}
        return ev.buffer_for(store, self.target.id)

    def info_rows(self):
        a = self.target
        worst = self.findings[0].severity if self.findings else ""
        return [("Subscription", self.app.context_for(a), ""),
                ("Environment", a.env, f"bold {C_SCOPE}"),
                ("App", a.name, ""),
                ("Status", a.status, STYLE.get(a.status, "")),
                ("Findings", str(len([f for f in self.findings if f.severity != OK])) if self.findings else "…",
                 f"bold {C_ALERT}" if worst == CRITICAL else f"bold {C_OK}"),
                ("Azure", dt.headline(self.detectors)[7:] if self.detectors is not None else "…", "dim"),
                ("Checked", self.checked or "…", "dim")]

    def _message(self, text: str, style: str = "dim") -> None:
        self.query_one("#diag", Static).update(Text(text, style=style))

    @work(thread=True, exclusive=True, group="diagnose", exit_on_error=False)
    def load(self) -> None:
        call = self.call_ui
        call(self.app._pet_react, "working", 30.0)
        try:
            data = collect(self.app.az, self.target, self.buffer)
            target = data.pop("console_target")
            self._targets = data.pop("log_targets")
            self._base = {k: data[k] for k in ("app_json", "revisions", "replicas", "system_lines", "errors")}
            findings = analyze(self.target, **data)
            self._point_logs(findings, target)
        except Exception as exc:  # the screen must never be blank
            call(self._message, f"Diagnosis failed: {exc}", C_ALERT)
            call(self.app._pet_react, "error", 5.0)
            return
        call(self._show, findings, self._checked_text(data))

    @work(thread=True, exclusive=True, group="diagnose-detectors", exit_on_error=False)
    def load_detectors(self) -> None:
        """Azure's own diagnostics, read next to the evidence collection and never blocking it."""
        try:
            found, error = read_detectors(self.app.az, self.target.id), ""
        except Exception as exc:
            found, error = None, str(exc) or exc.__class__.__name__
        self.call_ui(self._detectors_ready, found, error)

    def _detectors_ready(self, found: list[dt.Detector] | None, error: str) -> None:
        self.detectors, self.detector_error = found, error
        if self.findings:
            self._show(self.findings, self.checked, True)
        self.refresh_chrome()

    def _poll(self) -> None:
        if self._base is not None and self._targets and self.app.screen is self:
            self.poll_logs()

    @work(thread=True, exclusive=True, group="diagnose-poll", exit_on_error=False)
    def poll_logs(self) -> None:
        """Read the log tails again and merge them into this session's history; Azure state is reused."""
        try:
            window, groups, problems = read_logs(self.app.az, self.target, self._targets, self.buffer)
        except Exception:
            return  # a failed poll keeps what is shown
        data = dict(self._base, log_window=window, error_groups=groups)
        data["errors"] = list(self._base["errors"]) + problems
        findings = analyze(self.target, **data)
        self._point_logs(findings, self._targets[0][:3] if self._targets else None)
        self.call_ui(self._show, findings, self._checked_text(data), True)

    @staticmethod
    def _point_logs(findings: list[Finding], target) -> None:
        if target:
            for f in findings:
                if f.category == "console" and not f.target:
                    f.target = target

    @staticmethod
    def _checked_text(data: dict) -> str:
        revs, reps = len(data["revisions"]), sum(len(r) for r in data["replicas"].values())
        events = len(data["system_lines"])
        window: ev.Window = data.get("log_window") or ev.window_of([])
        return (f"{revs} rev{'s' if revs != 1 else ''} · {reps} replica{'s' if reps != 1 else ''} · "
                f"{events} event{'s' if events != 1 else ''} · logs: {window.describe()}")

    def _show(self, findings: list[Finding], checked: str, polled: bool = False) -> None:
        self.findings, self.checked = findings, checked
        if polled:
            self.ai_result = None
        t = Text()
        logs_hint_shown = False
        for f in findings:
            label, style = BADGE.get(f.severity, ("", ""))
            t.append(f" {label} ", style=style)
            t.append(f"  {f.title}", style="bold")
            if f.confidence:
                t.append(f"   confidence {f.confidence.upper()}",
                         style=f"bold {C_OK}" if f.confidence == HIGH else "dim" if f.confidence == LOW else C_KEY)
            t.append("\n")
            if f.detail:
                t.append(f"   {f.detail}\n")
            for line in f.evidence:
                t.append(f"   │ {line}\n", style="dim")
            for hint in f.hints:
                t.append("   → ", style=f"bold {C_LABEL}")
                t.append(f"{hint}\n", style=C_LABEL)
            if f.target and f.target[1] and not logs_hint_shown:
                logs_hint_shown = True
                t.append(f"   press l for the logs of {f.target[2]} in {f.target[1]}\n", style=f"bold {C_KEY}")
            t.append("\n")
        t.append_text(detector_text(self.detectors, self.detector_error))
        if self.ai_loading:
            t.append("AI assist · requesting explanation…\n", style=f"bold {C_KEY}")
        elif self.ai_error:
            t.append(f"AI assist unavailable · {self.ai_error}\n", style=f"bold {C_ALERT}")
        elif self.ai_result:
            result = self.ai_result
            t.append("AI ASSIST · UNVERIFIED · cross-check against the evidence above\n", style=f"bold {C_KEY}")
            t.append(f"Problem: {result.problem}\nFailure point: {result.failure_point}\n"
                     f"Probable cause ({result.confidence} confidence): {result.probable_cause}\n")
            for title, items in (("Evidence", result.evidence), ("Missing or suspicious", result.missing_or_suspicious),
                                 ("Next checks", result.next_checks)):
                if items:
                    t.append(f"{title}:\n", style="bold")
                    for item in items:
                        t.append(f"  • {item}\n")
        self.query_one("#diag", Static).update(t)
        problems = [f for f in findings if f.severity in (CRITICAL, WARNING)]
        self.set_frame("why", self.target.name, len(problems))
        azure = dt.headline(self.detectors) if self.detectors else ""
        self.query_one("#frame").border_subtitle = f"{azure} · {checked}" if azure else checked
        if not polled:
            self.app._pet_react("error" if problems else "success", 4.0)
        self.refresh_chrome()

    # ---- actions
    def action_ai_explain(self) -> None:
        config = self.app.config.ai
        if not config.enabled:
            self.app.notify("AI is disabled. Set [ai].enabled = true in your config to opt in.",
                            severity="warning", timeout=8)
            return
        from .. import governance
        if not governance.allows_integration(self.app.config, "ai", config.provider):
            self.app.notify(f"AI ({config.provider}) is blocked by team policy ([ai] in the team policy file).",
                            severity="warning", timeout=8)
            return
        if not self.findings or not self._base:
            self.app.notify("Wait for the evidence-based diagnosis to finish first.", severity="warning")
            return
        provider = ai_mod.provider_name(config)
        self.app.push_screen(
            ConfirmScreen(f"Send a minimized diagnosis summary and sanitized evidence excerpts to {provider}?\n\n"
                          "Review logs before sending. AI output is advisory only and cannot run actions."),
            self._ai_confirmed,
        )

    def _ai_confirmed(self, confirmed: bool | None) -> None:
        if not confirmed:
            return
        packet = ai_mod.evidence_packet(self.target, self.findings, self._base or {})
        self.ai_result, self.ai_error, self.ai_loading = None, "", True
        self._show(self.findings, self.checked)
        self._request_ai(packet)

    @work(thread=True, exclusive=True, group="ai-diagnosis", exit_on_error=False)
    def _request_ai(self, packet: dict) -> None:
        try:
            provider = ai_mod.create_provider(self.app.config.ai)
            result = provider.diagnose(packet)
        except ai_mod.AIError as exc:
            self.app.call_from_thread(self._ai_failed, str(exc))
        except Exception:
            self.app.call_from_thread(
                self._ai_failed, "Unexpected provider error; deterministic findings are unchanged.")
        else:
            self.app.call_from_thread(self._ai_received, result)

    def _ai_failed(self, message: str) -> None:
        if self.app.screen is not self:
            return
        self.ai_loading, self.ai_error = False, message
        self._show(self.findings, self.checked)

    def _ai_received(self, result: ai_mod.Diagnosis) -> None:
        if self.app.screen is not self:
            return
        self.ai_loading, self.ai_result = False, result
        self._show(self.findings, self.checked)

    def action_reload(self) -> None:
        self.ai_result, self.ai_error = None, ""
        self._message("checking again…")
        self.detectors, self.detector_error = None, ""
        self.load()
        self.load_detectors()

    def action_logs(self) -> None:
        target = next((f.target for f in self.findings if f.target and f.target[1]), None)
        if not target:
            self.app.notify("No replica to read logs from (none is running).", severity="warning")
            return
        self.app.push_screen(LogScreen(self.target, *target))

    def action_copy_report(self) -> None:
        if not self.findings:
            self.app.notify("Still checking…", severity="warning")
            return
        self.app.copy_text(self.report(), "diagnosis report")

    def report(self) -> str:
        """The copied report: acapilot's findings, then Azure's detectors, all passed through masking."""
        text = report_text(self.target, self.findings)
        if self.detectors:
            text += "\n" + "\n".join(dt.report_lines(self.detectors)) + "\n"
        elif self.detector_error:
            text += f"\nAzure diagnostics unavailable: {self.detector_error}\n"
        return masking.redact(text)
