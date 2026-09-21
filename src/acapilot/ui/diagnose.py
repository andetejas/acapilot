"""Diagnose screen: why is this app failing, in plain language, with evidence and next steps."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, VerticalScroll
from textual.widgets import Static

from ..branding import C_ALERT, C_KEY, C_LABEL, C_OK, C_SCOPE
from ..constants import STYLE
from ..diagnose import CRITICAL, INFO, OK, WARNING, Finding, analyze, report_text
from ..logs import LogStyler
from ..models import AppInfo
from ..util import _p
from .chrome import Crumbs, K9sScreen
from .logs import LogScreen

BADGE = {CRITICAL: ("CRITICAL", f"bold black on {C_ALERT}"), WARNING: ("WARNING", "bold black on #ffd866"),
         INFO: ("INFO", f"bold black on {C_KEY}"), OK: ("OK", f"bold black on {C_OK}")}


def error_lines(raw_lines: list[str], limit: int = 8) -> list[str]:
    """Keep the error lines (and the stack frames that follow them) from raw container output."""
    styler, kept = LogStyler(), []
    for raw in raw_lines:
        text, level = styler.style(raw)
        if level == "error" and text.plain.strip():
            kept.append(text.plain)
    return kept[-limit:]


def collect(az, app: AppInfo) -> dict:
    """Everything analyze() needs. Each part is optional: a failure is recorded, never raised."""
    errors: list[str] = []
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

    # Container output from the most suspicious container: restarted or not ready first.
    candidates = [(int(c.get("restartCount") or 0), c.get("ready") is not False, rev, rep["name"], c.get("name"))
                  for rev, reps in replicas.items() for rep in reps for c in _p(rep, "containers") or []]
    console: list[str] = []
    target = None
    if candidates:
        candidates.sort(key=lambda x: (-x[0], x[1]))
        _, _, rev, rep, cname = candidates[0]
        target = (rev, rep, cname)
        try:
            console = error_lines(az.recent_logs(app, "console", rev, rep, cname, tail=150))
        except Exception as exc:
            errors.append(f"container output: {exc}")
    return {"app_json": app_json, "revisions": revisions, "replicas": replicas, "system_lines": system_lines,
            "console_lines": console, "errors": errors, "console_target": target}


class DiagnoseScreen(K9sScreen):
    AUTO_FOCUS = "#diag-scroll"
    HINTS = (("l", "Logs of culprit"), ("y", "Copy report"), ("r", "Re-check"), ("esc", "Back"))
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("l", "logs", "Logs"),
        Binding("y", "copy_report", "Copy report"),
        Binding("r", "reload", "Re-check"),
    ]

    def __init__(self, target: AppInfo) -> None:
        super().__init__()
        self.target = target
        self.findings: list[Finding] = []
        self.checked = ""

    @property
    def CRUMBS(self):
        return ["apps", self.target.env, self.target.name, "why"]

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        with Container(id="frame"):
            with VerticalScroll(id="diag-scroll"):
                yield Static(id="diag")
        yield Crumbs(id="crumbs-bar")

    def on_mount(self) -> None:
        self.refresh_chrome()
        self.set_crumbs(self.CRUMBS)
        self.set_frame("why", self.target.name)
        self._message("checking revisions, replicas, system events and container output…")
        self.load()

    def info_rows(self):
        a = self.target
        worst = self.findings[0].severity if self.findings else ""
        return [("Subscription", self.app.context_for(a), ""),
                ("Environment", a.env, f"bold {C_SCOPE}"),
                ("App", a.name, ""),
                ("Status", a.status, STYLE.get(a.status, "")),
                ("Findings", str(len([f for f in self.findings if f.severity != OK])) if self.findings else "…",
                 f"bold {C_ALERT}" if worst == CRITICAL else f"bold {C_OK}"),
                ("Checked", self.checked or "…", "dim")]

    def _message(self, text: str, style: str = "dim") -> None:
        self.query_one("#diag", Static).update(Text(text, style=style))

    @work(thread=True, exclusive=True, group="diagnose", exit_on_error=False)
    def load(self) -> None:
        call = self.app.call_from_thread
        call(self.app._pet_react, "working", 30.0)
        try:
            data = collect(self.app.az, self.target)
            target = data.pop("console_target")
            findings = analyze(self.target, **data)
            if target:
                for f in findings:
                    if f.category == "console" and not f.target:
                        f.target = target
        except Exception as exc:  # the screen must never be blank
            call(self._message, f"Diagnosis failed: {exc}", C_ALERT)
            call(self.app._pet_react, "error", 5.0)
            return
        revs, reps = len(data["revisions"]), sum(len(r) for r in data["replicas"].values())
        events = len(data["system_lines"])
        checked = (f"{revs} rev{'s' if revs != 1 else ''} · {reps} replica{'s' if reps != 1 else ''} · "
                   f"{events} event{'s' if events != 1 else ''}")
        call(self._show, findings, checked)

    def _show(self, findings: list[Finding], checked: str) -> None:
        self.findings, self.checked = findings, checked
        t = Text()
        logs_hint_shown = False
        for f in findings:
            label, style = BADGE.get(f.severity, ("", ""))
            t.append(f" {label} ", style=style)
            t.append(f"  {f.title}\n", style="bold")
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
        self.query_one("#diag", Static).update(t)
        problems = [f for f in findings if f.severity in (CRITICAL, WARNING)]
        self.set_frame("why", self.target.name, len(problems))
        self.query_one("#frame").border_subtitle = checked
        self.app._pet_react("error" if problems else "success", 4.0)
        self.refresh_chrome()

    # ---- actions
    def action_reload(self) -> None:
        self._message("checking again…")
        self.load()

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
        self.app.copy_text(report_text(self.target, self.findings), "diagnosis report")
