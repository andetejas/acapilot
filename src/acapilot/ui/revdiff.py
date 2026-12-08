"""Revision diff screen: what changed between two revisions of one app (default: newest against last healthy)."""
from __future__ import annotations

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.widgets import DataTable

from .. import compare, revdiff
from ..branding import C_ALERT, C_OK, C_SCOPE
from ..models import AppInfo
from ..util import _p, age, rev_suffix
from .chrome import K9sScreen
from .compare import MARK, shorten_pair


class RevDiffScreen(K9sScreen):
    AUTO_FOCUS = "#diff"
    HINTS = (("t", "Rank suspects"), ("a", "Show all / differences"), ("s", "Swap"), ("[ ]", "Older / newer pair"),
             ("y", "Copy report"), ("esc", "Back"))
    HELP_SECTION = "Revision diff"
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("t", "toggle_ranked", "Rank suspects"),
        Binding("a", "toggle_all", "All / differences"),
        Binding("s", "swap", "Swap"),
        Binding("left_square_bracket", "older", "Older", show=False),
        Binding("right_square_bracket", "newer", "Newer", show=False),
        Binding("y", "copy_report", "Copy report"),
        Binding("r", "reload", "Re-read"),
    ]

    def __init__(self, target: AppInfo, revision: str | None = None) -> None:
        super().__init__()
        self.target = target
        self.wanted = revision            # a revision picked on the app screen, or None for the default pair
        self.revisions: list[dict] = []
        self.pair: revdiff.Pair | None = None
        self.rows: list[compare.DiffRow] = []
        self.flipped = False
        self.show_all = False
        self.ranked = False
        self.error = ""
        self.loaded = False

    @property
    def CRUMBS(self):
        return ["apps", self.target.name, "revision diff"]

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        with Container(id="frame"):
            yield DataTable(id="diff", cursor_type="row", zebra_stripes=False)
        yield from self.footer()

    def on_mount(self) -> None:
        self._columns()
        self.set_crumbs(self.CRUMBS)
        self.set_frame("revision diff", self.target.name)
        self.query_one("#diff", DataTable).add_row("", Text("reading revisions...", style="dim"), "", "", "")
        self.refresh_chrome()
        self.load()

    # ---- what is on screen
    def _sides(self) -> tuple[dict, dict]:
        older, newer = self.pair.older, self.pair.newer
        return (newer, older) if self.flipped else (older, newer)

    def _label(self, revision: dict) -> str:
        return rev_suffix(revision.get("name", ""), self.target.name) or revision.get("name", "")

    def _columns(self) -> None:
        table = self.query_one("#diff", DataTable)
        table.clear(columns=True)
        left_name, right_name = "OLDER", "NEWER"
        if self.pair:
            left, right = self._sides()
            left_name, right_name = self._label(left).upper(), self._label(right).upper()
            if self.flipped:
                left_name, right_name = f"{left_name} (newer)", f"{right_name} (older)"
        table.add_column("", key="mark", width=2)
        table.add_column("ITEM", key="item", width=30)
        half = max(20, (self.size.width - 58) // 2) if self.size.width else None
        table.add_column(left_name, key="left", width=half)
        table.add_column(right_name, key="right", width=half)
        table.add_column("", key="note", width=18)

    def info_rows(self):
        if not self.pair:
            return [("App", self.target.name, f"bold {C_SCOPE}"), ("Environment", self.target.env, "dim"),
                    ("Revisions", str(len(self.revisions)) if self.loaded else "…", ""),
                    ("Diff", self.error or ("needs two revisions" if self.loaded else "reading…"), "dim")]
        left, right = self._sides()
        changed = [r for r in self.rows if r.differs]

        def describe(revision: dict) -> str:
            return (f"{self._label(revision)} · {_p(revision, 'healthState') or '-'} · "
                    f"{age(_p(revision, 'createdTime'))} ago")
        return [("App", f"{self.target.name} · {self.target.env}", f"bold {C_SCOPE}"),
                ("Left", describe(left), ""), ("Right", describe(right), ""),
                ("Changed", revdiff.headline(self.rows), f"bold {C_ALERT}" if changed else f"bold {C_OK}"),
                ("Top suspect", self._top_suspect(), "dim"),
                ("Pair", self.pair.reason, "dim"),
                ("View", "ranked by suspicion" if self.ranked else
                 "all items" if self.show_all else "differences only", "")]

    def _top_suspect(self) -> str:
        rows = revdiff.swap(self.rows) if self.flipped else self.rows
        ranked = revdiff.rank(rows)
        if not ranked:
            return "-"
        top = ranked[0]
        return f"{top.row.item} ({top.level}): {top.reasons[0]}"

    # ---- loading
    @work(thread=True, exclusive=True, group="revdiff", exit_on_error=False)
    def load(self) -> None:
        call = self.call_ui
        try:
            revisions = self.app.az.revisions(self.target.id)
        except Exception as exc:
            call(self._failed, str(exc))
            return
        call(self._show, revisions)

    def _failed(self, message: str) -> None:
        self.error, self.loaded = message, True
        table = self.query_one("#diff", DataTable)
        table.clear()
        table.add_row("", Text(f"Could not read the revisions: {message}", style=C_ALERT), "", "", "")
        self.refresh_chrome()

    def _show(self, revisions: list) -> None:
        self.revisions, self.loaded, self.error = revisions, True, ""
        self.pair = (revdiff.pair_for(revisions, self.wanted) if self.wanted else None) or revdiff.pick_pair(revisions)
        self._recompute()

    def _recompute(self) -> None:
        self.rows = revdiff.diff_revisions(self.pair.older, self.pair.newer) if self.pair else []
        self._columns()
        self._draw_rows()

    def _draw_rows(self) -> None:
        table = self.query_one("#diff", DataTable)
        table.clear()
        if not self.pair:
            note = ("This app has only one revision, so there is nothing to compare."
                    if len(self.revisions) < 2 else "That revision has no earlier revision to compare with.")
            table.add_row("", Text(note, style="dim"), "", "", "")
            self.set_frame("revision diff", self.target.name, 0)
            self.refresh_chrome()
            return
        rows = revdiff.swap(self.rows) if self.flipped else self.rows
        left, right = self._sides()
        if self.ranked:
            self._draw_ranked(table, rows, left, right)
            return
        area, shown = "", 0
        for i, row in enumerate(rows):
            if not self.show_all and not row.differs:
                continue
            if row.area != area:
                area = row.area
                table.add_row("", Text(compare.AREA_TITLES[area], style=f"bold {C_SCOPE}"), "", "", "",
                              key=f"area-{area}")
            mark, style = MARK[row.status]
            lv, rv = shorten_pair(row.left, row.right)
            note = {compare.ONLY_LEFT: f"only in {self._label(left)}",
                    compare.ONLY_RIGHT: f"only in {self._label(right)}"}.get(row.status, "")
            table.add_row(Text(mark, style=style), row.item, Text(lv or "—", style="" if lv else "dim"),
                          Text(rv or "—", style="" if rv else "dim"), Text(note, style="dim"), key=f"row-{i}")
            shown += 1
        if shown:
            table.move_cursor(row=1)
        else:
            table.add_row("", Text("The two revisions have the same image, resources, scale, environment and "
                                   "probes. Press a to see every item.", style=f"bold {C_OK}"), "", "", "")
        self.set_frame("revision diff", self.target.name, sum(1 for r in self.rows if r.differs))
        self.query_one("#frame").border_subtitle = ("≠ different  ◀ ▶ one side only  = same   secrets are masked   "
                                                    "changes outside the template (traffic, restarts) do not show")
        self.refresh_chrome()

    def _draw_ranked(self, table: DataTable, rows: list[compare.DiffRow], left: dict, right: dict) -> None:
        ranked = revdiff.rank(rows)
        level_style = {"high": f"bold {C_ALERT}", "medium": "bold", "low": "dim"}
        for i, suspect in enumerate(ranked, 1):
            row = suspect.row
            lv, rv = shorten_pair(row.left, row.right)
            table.add_row(Text(str(i), style="dim"), f"{row.item} ({compare.AREA_TITLES[row.area]})",
                          Text(lv or "—", style="" if lv else "dim"), Text(rv or "—", style="" if rv else "dim"),
                          Text(f"{suspect.level} {suspect.score}", style=level_style[suspect.level]), key=f"row-{i}")
            table.add_row("", Text("  " + "; ".join(suspect.reasons), style="dim"), "", "", "")
        if ranked:
            table.move_cursor(row=0)
        else:
            table.add_row("", Text("No differences to rank. Press t to go back.", style=f"bold {C_OK}"), "", "", "")
        self.set_frame("revision diff", self.target.name, len(ranked))
        self.query_one("#frame").border_subtitle = "score is a guide to where to look first, not a verdict"
        self.refresh_chrome()

    # ---- actions
    def action_toggle_ranked(self) -> None:
        self.ranked = not self.ranked
        if self.pair:
            self._draw_rows()
        self.refresh_chrome()

    def action_toggle_all(self) -> None:
        self.show_all = not self.show_all
        if self.pair:
            self._draw_rows()
        self.refresh_chrome()

    def action_swap(self) -> None:
        if not self.pair:
            return
        self.flipped = not self.flipped
        self._columns()
        self._draw_rows()

    def action_older(self) -> None:
        if not self.pair:
            return
        step = revdiff.step_older(self.revisions, self.pair)
        if step is None:
            self.app.notify("There is no older revision to compare with", severity="warning")
            return
        self.pair = step
        self._recompute()

    def action_newer(self) -> None:
        if not self.pair:
            return
        step = revdiff.step_newer(self.revisions, self.pair)
        if step is None:
            self.app.notify("The left side is already the revision just before the right one", severity="warning")
            return
        self.pair = step
        self._recompute()

    def action_reload(self) -> None:
        self.rows, self.pair, self.loaded = [], None, False
        self._draw_rows()
        self.load()

    def action_copy_report(self) -> None:
        if not self.pair:
            self.app.notify("Nothing to copy yet", severity="warning")
            return
        self.app.copy_text(revdiff.report_text(self.target.name, self.pair, self.rows), "revision diff")
