"""Confirmation dialog and the ? help screen."""
from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Label, Static

from ..branding import C_ACTION, C_KEY, C_LABEL, C_SCOPE


class HelpScreen(ModalScreen):
    BINDINGS = [Binding("escape,q,question_mark", "app.pop_screen", "Back")]

    SECTIONS = (
        ("Apps list", (("enter", "open app"), ("d", "describe"), ("l", "logs"),
                       ("x", "shell in a new terminal tab"), ("X", "shell in this terminal"),
                       ("/", "filter rows"), (":", "command (env name, all, problems, help, quit)"),
                       ("1-9 / 0", "jump to environment / all"), ("e", "cycle environment"),
                       ("p", "problems only"), ("o", "open in Azure portal"), ("u", "open app URL"),
                       ("r", "refresh now"), ("?", "this help"), ("q", "quit"))),
        ("App detail", (("enter / l", "logs for the selected replica"), ("d", "describe this revision"),
                        ("x / X", "shell: new tab / here"), ("R", "restart revision"),
                        ("a", "show inactive revisions too"), ("r", "refresh"), ("esc", "back"))),
        ("Describe", (("1-7", "overview, service, containers, env, secrets, scale, json"),
                      ("s", "show / hide secret values"), ("y", "copy selected value"),
                      ("r", "refresh"), ("esc", "back"))),
        ("Logs", (("drag + ctrl+c", "select and copy lines"), ("y", "copy all visible lines"),
                  ("s", "save to file"), ("e", "errors only"), ("w", "wrap long lines"),
                  ("f", "follow on/off"), ("c", "clear"), ("esc", "back"))),
    )

    def compose(self) -> ComposeResult:
        with Vertical(id="help"):
            yield Static(Text("ACAPILOT help", style=f"bold {C_LABEL}"))
            with VerticalScroll():
                yield Static(self._body())
            yield Static(Text("esc / q to close", style="dim"))

    def _body(self) -> Text:
        t = Text()
        for title, keys in self.SECTIONS:
            t.append(f"\n{title}\n", style=f"bold {C_SCOPE}")
            for key, action in keys:
                t.append(f"{key:>16}  ", style=f"bold {C_KEY}")
                t.append(f"{action}\n", style=C_ACTION)
        return t


class ConfirmScreen(ModalScreen[bool]):
    BINDINGS = [Binding("y", "answer(True)", "Yes"), Binding("n,escape", "answer(False)", "No")]

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Label(Text(self.message))
            yield Label(Text.from_markup("\n[b]y[/b] confirm    [b]n[/b] cancel"))

    def action_answer(self, value: bool) -> None:
        self.dismiss(value)
