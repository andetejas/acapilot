"""Read-only screen for recent local action-audit metadata."""
from __future__ import annotations

from datetime import timedelta

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import DataTable, Static


class AuditScreen(ModalScreen):
    BINDINGS = [Binding("escape", "app.pop_screen", "Back")]
    DEFAULT_CSS = """
    AuditScreen { align: center middle; }
    #audit-panel { width: 110; height: 80%; padding: 1 2; border: round $primary; background: $surface; }
    #audit-table { height: 1fr; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="audit-panel"):
            yield Static(Text("Recent audit events · local metadata only", style="bold"))
            yield DataTable(id="audit-table", cursor_type="row")
            yield Static(Text("esc close · Azure RBAC and Azure Policy remain authoritative", style="dim"))

    def on_mount(self) -> None:
        from .. import audit
        table = self.query_one("#audit-table", DataTable)
        table.add_column("UTC", width=22)
        table.add_column("ACTOR", width=24)
        table.add_column("ACTION", width=28)
        table.add_column("OUTCOME", width=12)
        table.add_column("RESOURCE")
        for row in audit.read(timedelta(days=7)):
            table.add_row(row["timestamp"], row.get("actor", "unknown"), row["action"],
                          row["outcome"], row["resource"])
        if not table.row_count:
            table.add_row("", "", "", "", "No events in the last 7 days.")
        table.focus()
