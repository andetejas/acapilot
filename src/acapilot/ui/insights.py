"""Metrics and changes for one app: CPU, memory, requests, response time, replicas and restarts as text charts
(1h / 6h / 24h), and who changed, deployed or restarted it (activity log, last 90 days)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.widgets import DataTable, Static

from .. import insights
from ..branding import C_ALERT, C_KEY, C_LABEL, C_OK, C_SCOPE
from ..models import AppInfo
from .chrome import K9sScreen

KIND_STYLE = {"user": "", "pipeline": C_KEY, "identity": C_SCOPE, "unknown": "dim"}


class InsightsScreen(K9sScreen):
    AUTO_FOCUS = "#changes"
    HINTS = (("1", "1 hour"), ("2", "6 hours"), ("3", "24 hours"), ("r", "Refresh"), ("esc", "Back"))
    HELP_SECTION = "Metrics"
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("1", "window('1h')", "1h"),
        Binding("2", "window('6h')", "6h"),
        Binding("3", "window('24h')", "24h"),
        Binding("r", "reload", "Refresh"),
    ]

    def __init__(self, target: AppInfo, window: str = "1h") -> None:
        super().__init__()
        self.target, self.window = target, window
        self.series: dict[str, insights.Series] = {}
        self.changes: list[insights.Change] = []
        self.metrics_error = self.activity_error = ""
        self._activity_loaded = False

    @property
    def CRUMBS(self):
        return ["apps", self.target.env, self.target.name, "metrics"]

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        with Container(id="frame"):
            with Vertical():
                yield Static(id="charts")
                yield Static(Text(" Changes · activity log, last 90 days", style=f"bold {C_LABEL}"), id="changes-title")
                yield DataTable(id="changes", cursor_type="row")
        yield from self.footer()

    def on_mount(self) -> None:
        table = self.query_one("#changes", DataTable)
        for label, width in (("WHEN", 18), ("WHO", 44), ("WHAT", 24), ("RESULT", 10)):
            table.add_column(label, width=width)
        table.add_row("", Text("reading...", style="dim"), "", "")
        self.set_crumbs(self.CRUMBS)
        self._frame()
        self.query_one("#charts", Static).update(Text("reading... metrics (esc cancels)", style="dim"))
        self.refresh_chrome()
        self.load(True)

    def info_rows(self):
        last = next((c for c in self.changes if c.what == "updated" and c.status == "succeeded"), None)
        return [("App", self.target.name, "bold"), ("Environment", self.target.env, f"bold {C_SCOPE}"),
                ("Window", self.window, f"bold {C_KEY}"),
                ("Last update", f"{last.when_text()} by {last.who}" if last else ("…" if not self._activity_loaded
                                                                                  else "none in 90 days"), "")]

    def _frame(self) -> None:
        self.set_frame("metrics", self.target.name)
        self.query_one("#frame").border_subtitle = f"Azure Monitor · {self.window} · 1/2/3 to change"

    @work(thread=True, exclusive=True, group="insights-screen", exit_on_error=False)
    def load(self, with_activity: bool = False) -> None:
        az, call, window = self.app.az, self.call_ui, self.window
        names = getattr(getattr(self.app, "config", None), "pipelines", None)
        names = names if isinstance(names, dict) else {}

        def read_metrics():
            try:
                return insights.parse_metrics(az.metrics(self.target.id, window)), ""
            except Exception as exc:
                return {}, str(exc)

        def read_activity():
            try:
                return insights.parse_activity(az.activity(self.target.id), names), ""
            except Exception as exc:
                return [], str(exc)
        with ThreadPoolExecutor(max_workers=2) as pool:
            metrics_job = pool.submit(read_metrics)
            activity_job = pool.submit(read_activity) if with_activity else None
            series, metrics_error = metrics_job.result()
            changes = activity_job.result() if activity_job else None
        call(self._show, window, series, metrics_error, changes)

    def _show(self, window, series, metrics_error, changes) -> None:
        if window != self.window:
            return  # the user switched window while this was loading; that load will show
        self.series, self.metrics_error = series, metrics_error
        if changes is not None:
            self.changes, self.activity_error = changes
            self._activity_loaded = True
            self._fill_changes()
        self._draw_charts()
        self.refresh_chrome()

    def _draw_charts(self) -> None:
        box = self.query_one("#charts", Static)
        if self.metrics_error:
            box.update(Text(f"Could not read metrics: {self.metrics_error[:300]}\nReading metrics needs the "
                            "Reader (or Monitoring Reader) role on the app.", style=C_ALERT))
            return
        width = max(20, (self.size.width or 140) - 64)
        t = Text()
        for key, _name, _aggregation, label, kind in insights.METRICS:
            series = self.series.get(key)
            t.append(f" {label:<14}", style=C_LABEL)
            if not series or not series.values:
                t.append("no data in this window\n", style="dim")
                continue
            chart = insights.sparkline([v for _, v in series.points], width)
            alert = key == "restarts" and (series.peak or 0) > 0
            t.append(chart, style=C_ALERT if alert else C_OK)
            t.append(f"  {insights.headline(series):>14}", style="bold")
            t.append(f"   avg {insights.human(series.mean, kind)} · max {insights.human(series.peak, kind)}\n",
                     style="dim")
        box.update(t)

    def _fill_changes(self) -> None:
        table = self.query_one("#changes", DataTable)
        table.clear()
        if self.activity_error:
            table.add_row("", Text(f"Could not read the activity log: {self.activity_error[:120]}", style=C_ALERT),
                          "", "")
            return
        if not self.changes:
            table.add_row("", Text("no changes in the last 90 days", style="dim"), "", "")
            return
        for change in self.changes[:50]:
            table.add_row(change.when_text(), Text(change.who, style=KIND_STYLE.get(change.kind, "")), change.what,
                          Text(change.status, style=C_OK if change.status == "succeeded" else C_ALERT))

    def action_window(self, window: str) -> None:
        if window == self.window:
            return
        self.window = window
        self._frame()
        self.query_one("#charts", Static).update(Text(f"reading... {window} of metrics", style="dim"))
        self.refresh_chrome()
        self.load()

    def action_reload(self) -> None:
        self.load(True)
