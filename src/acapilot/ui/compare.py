"""Compare screen: the same app in two environments (for example DEV and UAT), side by side."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, OptionList, Static
from textual.widgets.option_list import Option

from .. import compare
from ..branding import C_ALERT, C_KEY, C_LABEL, C_OK, C_SCOPE
from ..models import AppInfo
from .chrome import K9sScreen

MARK = {compare.SAME: ("=", "dim"), compare.EXPECTED: ("≈", C_KEY), compare.CHANGED: ("≠", f"bold {C_ALERT}"),
        compare.ONLY_LEFT: ("◀", f"bold {C_LABEL}"), compare.ONLY_RIGHT: ("▶", f"bold {C_LABEL}")}


def shorten_pair(left: str, right: str) -> tuple[str, str]:
    """Two long values that share a start (the same image repository) show only the part that differs."""
    if len(left) < 40 or len(right) < 40 or ":" not in left or ":" not in right:
        return left, right
    lrepo, ltag = left.rsplit(":", 1)
    rrepo, rtag = right.rsplit(":", 1)
    if lrepo == rrepo:
        name = lrepo.rsplit("/", 1)[-1]
        return f"…/{name}:{ltag}", f"…/{name}:{rtag}"
    return left, right


class PickAppScreen(ModalScreen[str | None]):
    """Choose the app to compare with. Likely matches (same name in another environment) come first."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, source: AppInfo, likely: list[AppInfo], others: list[AppInfo]) -> None:
        super().__init__()
        self.source, self.likely, self.others = source, likely, others

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(Text(f"Compare {self.source.name} ({self.source.env}) with…", style=f"bold {C_LABEL}"))
            options: list[Option | None] = [Option(f"{a.name} · {a.env}", id=a.id) for a in self.likely]
            if self.likely and self.others:
                options.append(None)
            options += [Option(Text(f"{a.name} · {a.env}", style="dim"), id=a.id) for a in self.others]
            yield OptionList(*options, id="pick")
            yield Static(Text("↑/↓ choose   enter compare   esc cancel", style="dim"))

    def on_mount(self) -> None:
        self.query_one("#pick", OptionList).focus()

    @on(OptionList.OptionSelected, "#pick")
    def chosen(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


class CompareScreen(K9sScreen):
    AUTO_FOCUS = "#diff"
    HINTS = (("a", "Show all / differences"), ("s", "Swap sides"), ("y", "Copy report"), ("r", "Re-read"),
             ("esc", "Back"))
    HELP_SECTION = "Compare"
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("a", "toggle_all", "All / differences"),
        Binding("s", "swap", "Swap"),
        Binding("y", "copy_report", "Copy report"),
        Binding("r", "reload", "Re-read"),
    ]

    def __init__(self, left: AppInfo, right: AppInfo) -> None:
        super().__init__()
        self.left, self.right = left, right
        self.rows: list[compare.DiffRow] = []
        self.show_all = False
        self.error = ""

    @property
    def CRUMBS(self):
        return ["apps", self.left.name, "compare", self.right.env]

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        with Container(id="frame"):
            yield DataTable(id="diff", cursor_type="row", zebra_stripes=False)
        yield from self.footer()

    def on_mount(self) -> None:
        self._columns()
        self.set_crumbs(self.CRUMBS)
        self.set_frame("compare", f"{self.left.env} ↔ {self.right.env}")
        self.query_one("#diff", DataTable).add_row("", Text("reading both apps...", style="dim"), "", "", "")
        self.refresh_chrome()
        self.load()

    def _columns(self) -> None:
        table = self.query_one("#diff", DataTable)
        table.clear(columns=True)
        table.add_column("", key="mark", width=2)
        table.add_column("ITEM", key="item", width=30)
        half = max(20, (self.size.width - 58) // 2) if self.size.width else None
        table.add_column(self.left.env.upper(), key="left", width=half)
        table.add_column(self.right.env.upper(), key="right", width=half)
        table.add_column("", key="note", width=18)

    def info_rows(self):
        counts = compare.summary(self.rows)
        differ = counts[compare.CHANGED] + counts[compare.ONLY_LEFT] + counts[compare.ONLY_RIGHT]
        return [("Left", f"{self.left.name} · {self.left.env}", f"bold {C_SCOPE}"),
                ("Right", f"{self.right.name} · {self.right.env}", f"bold {C_SCOPE}"),
                ("Different", str(differ) if self.rows else "…", f"bold {C_ALERT}" if differ else f"bold {C_OK}"),
                ("Env-name only", str(counts[compare.EXPECTED]) if self.rows else "…", C_KEY),
                ("Same", str(counts[compare.SAME]) if self.rows else "…", "dim"),
                ("View", "all items" if self.show_all else "differences only", "")]

    @work(thread=True, exclusive=True, group="compare", exit_on_error=False)
    def load(self) -> None:
        az, call = self.app.az, self.call_ui

        def read(app: AppInfo):
            data = az.app(app.id)
            try:
                revisions = az.revisions(app.id)
            except Exception:
                revisions = None
            return compare.snapshot(data, revisions)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                left, right = pool.map(read, (self.left, self.right))
        except Exception as exc:
            call(self._failed, str(exc))
            return
        call(self._show, compare.diff(left, right, self.left.env, self.right.env))

    def _failed(self, message: str) -> None:
        self.error = message
        table = self.query_one("#diff", DataTable)
        table.clear()
        table.add_row("", Text(f"Could not read the apps: {message}", style=C_ALERT), "", "", "")

    def _show(self, rows: list[compare.DiffRow]) -> None:
        self.rows, self.error = rows, ""
        self._draw_rows()

    def _draw_rows(self) -> None:
        table = self.query_one("#diff", DataTable)
        table.clear()
        area = ""
        shown = 0
        for i, row in enumerate(self.rows):
            if not self.show_all and not row.differs:
                continue
            if row.area != area:
                area = row.area
                table.add_row("", Text(compare.AREA_TITLES[area], style=f"bold {C_SCOPE}"), "", "", "",
                              key=f"area-{area}")
            mark, style = MARK[row.status]
            left, right = shorten_pair(row.left, row.right)
            lname = (compare.env_word(self.left.env) or "left").upper()
            rname = (compare.env_word(self.right.env) or "right").upper()
            note = {compare.EXPECTED: "env name only", compare.ONLY_LEFT: f"only in {lname}",
                    compare.ONLY_RIGHT: f"only in {rname}"}.get(row.status, "")
            table.add_row(Text(mark, style=style), row.item,
                          Text(left or "—", style="" if left else "dim"),
                          Text(right or "—", style="" if right else "dim"),
                          Text(note, style="dim"), key=f"row-{i}")
            shown += 1
        if shown:
            table.move_cursor(row=1)  # the first item, not the area heading above it
        else:
            table.add_row("", Text("No differences apart from environment names. Press a to see every item.",
                                   style=f"bold {C_OK}"), "", "", "")
        counts = compare.summary(self.rows)
        differ = counts[compare.CHANGED] + counts[compare.ONLY_LEFT] + counts[compare.ONLY_RIGHT]
        self.set_frame("compare", f"{self.left.env} ↔ {self.right.env}", differ)
        self.query_one("#frame").border_subtitle = ("≠ different  ≈ env name only  ◀ ▶ one side only  "
                                                    "= same   secrets are masked")
        self.refresh_chrome()

    # ---- actions
    def action_toggle_all(self) -> None:
        self.show_all = not self.show_all
        if self.rows:
            self._draw_rows()
        self.refresh_chrome()

    def action_swap(self) -> None:
        self.left, self.right = self.right, self.left
        self._columns()
        self.set_crumbs(self.CRUMBS)
        if self.rows:
            self.rows = [compare.DiffRow(r.area, r.item, r.right, r.left,
                                         {compare.ONLY_LEFT: compare.ONLY_RIGHT,
                                          compare.ONLY_RIGHT: compare.ONLY_LEFT}.get(r.status, r.status))
                         for r in self.rows]
            self._draw_rows()

    def action_reload(self) -> None:
        self.rows = []
        self._draw_rows()
        self.load()

    def action_copy_report(self) -> None:
        if not self.rows:
            self.app.notify("Still reading…", severity="warning")
            return
        self.app.copy_text(compare.report_text(self.left, self.right, self.rows), "comparison")


def start_compare(app, source: AppInfo, apps: list[AppInfo]) -> None:
    """Open the comparison: straight away when exactly one matching app exists, otherwise ask which one."""
    likely = compare.counterparts(source, apps)
    if len(likely) == 1:
        app.push_screen(CompareScreen(source, likely[0]))
        return
    others = sorted((a for a in apps if a.id != source.id and a not in likely), key=lambda a: (a.env, a.name))
    if not likely and not others:
        app.notify("There is no other app to compare with.", severity="warning")
        return
    by_id = {a.id: a for a in apps}

    def chosen(app_id: str | None) -> None:
        if app_id and app_id in by_id:
            app.push_screen(CompareScreen(source, by_id[app_id]))
    app.push_screen(PickAppScreen(source, likely, others), chosen)
