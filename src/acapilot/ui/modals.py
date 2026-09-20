"""Confirmation dialog and the ? help screen."""
from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Select, Static

from ..branding import C_ACTION, C_KEY, C_LABEL, C_SCOPE


class HelpScreen(ModalScreen):
    BINDINGS = [Binding("escape,q,question_mark", "app.pop_screen", "Back")]

    SECTIONS = (
        ("Apps list", (("enter", "open app"), ("d", "describe"), ("l", "logs"),
                       ("x", "shell in a new terminal tab"), ("X", "shell in this terminal"),
                       ("/", "filter rows"), (":", "command (env name, all, problems, help, quit)"),
                       ("1-9 / 0", "jump to environment / all"), ("e", "cycle environment"),
                       ("g", "choose subscription / resource group"), ("L", "Azure login"),
                       ("K", "Azure logout"),
                       ("p", "problems only"), ("o", "open in Azure portal"), ("u", "open app URL"),
                       ("r", "refresh now"), ("?", "this help"), ("q", "quit"))),
        ("App detail", (("enter / l", "logs for the selected replica"), ("d", "describe this revision"),
                        ("x / X", "shell: new tab / here"), ("R", "restart revision"),
                        ("a", "show inactive revisions too"), ("r", "refresh"), ("esc", "back"))),
        ("Describe", (("1-7", "overview, service, containers, env, secrets, scale, json"),
                      ("s", "show / hide secret values"), ("y", "copy selected value"),
                      ("r", "refresh"), ("esc", "back"))),
        ("Logs", (("drag + ctrl+c", "select and copy lines"), ("y", "copy all visible lines"),
                  ("s", "save to file"), ("m", "insert a stream marker"), ("e", "errors only"),
                  ("w", "wrap long lines"),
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


class ContextScreen(ModalScreen[tuple[str, str] | None]):
    """Choose the subscription and resource-group scope for the apps list."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(
        self,
        subscriptions: dict[str, str],
        resource_groups: dict[str, list[str]],
        selected_subscription: str = "",
        selected_resource_group: str = "",
    ) -> None:
        super().__init__()
        self.subscriptions = subscriptions
        self.resource_groups = resource_groups
        self.selected_subscription = selected_subscription
        self.selected_resource_group = selected_resource_group

    def compose(self) -> ComposeResult:
        sub_options = [("All subscriptions", "")]
        sub_options.extend((f"{name} ({sub_id})", sub_id)
                           for sub_id, name in sorted(self.subscriptions.items(), key=lambda x: x[1].lower()))
        rg_options = self._resource_group_options(self.selected_subscription)
        with Vertical(id="dialog"):
            yield Static(Text("Azure context", style=f"bold {C_LABEL}"))
            yield Label("Subscription")
            yield Select(sub_options, value=self.selected_subscription, id="context-subscription")
            yield Label("Resource group")
            yield Select(rg_options, value=self.selected_resource_group, id="context-resource-group")
            with Horizontal():
                yield Button("Apply", variant="primary", id="context-apply")
                yield Button("Cancel", id="context-cancel")

    def _resource_group_options(self, subscription: str) -> list[tuple[str, str]]:
        groups = self.resource_groups.get(subscription, []) if subscription else sorted(
            {group for values in self.resource_groups.values() for group in values}
        )
        return [("All resource groups", "")] + [(group, group) for group in groups]

    @on(Select.Changed, "#context-subscription")
    def subscription_changed(self, event: Select.Changed) -> None:
        resource_groups = self.query_one("#context-resource-group", Select)
        current = str(resource_groups.value or "")
        options = self._resource_group_options(str(event.value or ""))
        resource_groups.set_options(options)
        if current in {value for _, value in options}:
            resource_groups.value = current

    @on(Button.Pressed, "#context-apply")
    def apply(self) -> None:
        subscription = self.query_one("#context-subscription", Select).value
        resource_group = self.query_one("#context-resource-group", Select).value
        self.dismiss((str(subscription or ""), str(resource_group or "")))

    @on(Button.Pressed, "#context-cancel")
    def cancel(self) -> None:
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
