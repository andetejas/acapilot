"""Confirmation dialog and the ? help screen."""
from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static

from ..branding import C_ACTION, C_KEY, C_LABEL, C_SCOPE


class HelpScreen(ModalScreen):
    BINDINGS = [Binding("escape,q,question_mark", "app.pop_screen", "Back")]

    SECTIONS = (
        ("Apps list", (("enter", "open app"), ("w", "why is it failing? (diagnosis)"),
                       ("c", "compare with the same app in another environment"),
                       ("m", "metrics (1h/6h/24h) and who changed the app"), ("d", "describe"),
                       ("l", "logs"),
                       ("x", "shell in a new terminal tab"), ("X", "shell in this terminal"),
                       ("/", "search by app, environment, status, image or region"),
                       ("ctrl+p", "search apps and app actions"), ("click headers / s", "sort rows"),
                       ("s / S", "cycle sort field / reverse sort order"),
                       ("f", "filters: status, environment type, region"), ("F", "clear search and filters"),
                       ("v", "show / hide the preview panel"),
                       (":", "command: sub <name>, environment, all, problems, help, quit"),
                       ("1-9 / 0", "jump to environment / all"), ("e", "cycle environment"),
                       ("g", "switch subscription"), ("L", "Azure login"),
                       ("K", "Azure logout"),
                       ("U", "check for / install a new version"),
                       ("p", "problems only (not UP, IDLE or DEPLOYING)"), ("o", "open in Azure portal"),
                       ("u", "open app URL"),
                       ("r", "refresh now"), ("?", "this help"), ("q", "quit"))),
        ("App detail", (("enter / l", "logs for the selected replica"), ("w", "why is it failing?"),
                        ("d", "describe this revision"),
                        ("x / X", "shell: new tab / here"), ("R", "restart revision"),
                        ("a", "show inactive revisions too"), ("r", "refresh"), ("esc", "back"))),
        ("Why failing?", (("l", "logs of the container behind the top finding"),
                          ("y", "copy the report for a ticket or chat"), ("r", "check again"), ("esc", "back"))),
        ("Metrics", (("1 / 2 / 3", "last hour / 6 hours / 24 hours"), ("r", "read again"), ("esc", "back"))),
        ("Compare", (("a", "show every item / only differences"), ("s", "swap sides"),
                     ("y", "copy the differences for a ticket or chat"), ("r", "read both apps again"),
                     ("esc", "back"))),
        ("Describe", (("1-7", "overview, service, containers, env, secrets, scale, json"),
                      ("s", "show / hide secret values"), ("y", "copy selected value"),
                      ("r", "refresh"), ("esc", "back"))),
        ("Logs", (("drag + ctrl+c", "select and copy lines"), ("y", "copy all visible lines"),
                  ("s", "save to file"), ("m", "insert a stream marker"),
                  ("a", "app output + system events / app only / system only"), ("e", "errors only"),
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


class ContextScreen(ModalScreen[str | None]):
    """Search and choose the subscription scope for the apps list."""

    AUTO_FOCUS = "#context-subscription"
    BINDINGS = [
        Binding("escape", "cancel", "Cancel"),
        Binding("slash", "focus_search", "Search", show=False),
    ]

    def __init__(
        self,
        subscriptions: dict[str, str],
        selected_subscription: str = "",
    ) -> None:
        super().__init__()
        self.subscriptions = subscriptions
        self.selected_subscription = selected_subscription
        self._options: list[tuple[str, str]] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(Text("Subscriptions", style=f"bold {C_LABEL}"))
            yield Input(placeholder="type to search subscriptions… (press /)", id="subscription-search")
            yield Label("Subscription")
            yield Select(self._filtered_options(""), value=self.selected_subscription, id="context-subscription")
            yield Label(Text("↑/↓ choose   enter apply   / search   esc cancel", style="dim"))
            with Horizontal():
                yield Button("Apply", variant="primary", id="context-apply")
                yield Button("Cancel", id="context-cancel")

    def _filtered_options(self, query: str) -> list[tuple[str, str]]:
        q = query.strip().lower()
        options = [("All subscriptions", "")]
        options.extend((f"{name} ({sub_id})", sub_id)
                       for sub_id, name in sorted(self.subscriptions.items(), key=lambda x: x[1].lower())
                       if not q or q in name.lower() or q in sub_id.lower())
        self._options = options
        return options

    @on(Input.Changed, "#subscription-search")
    def search_changed(self, event: Input.Changed) -> None:
        select = self.query_one("#context-subscription", Select)
        current = str(select.value or "")
        options = self._filtered_options(event.value)
        select.set_options(options)
        select.value = current if current in {value for _, value in options} else ""

    @on(Button.Pressed, "#context-apply")
    def apply(self) -> None:
        subscription = self.query_one("#context-subscription", Select).value
        self.dismiss(str(subscription or ""))

    @on(Select.Changed, "#context-subscription")
    def selected(self, event: Select.Changed) -> None:
        search = self.query_one("#subscription-search", Input)
        if not search.has_focus and str(event.value or "") != self.selected_subscription:
            self.dismiss(str(event.value or ""))

    @on(Button.Pressed, "#context-cancel")
    def cancel(self) -> None:
        self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_focus_search(self) -> None:
        self.query_one("#subscription-search", Input).focus()


class PackageFolderScreen(ModalScreen[str | None]):
    """Ask where acapilot packages are kept (a folder, network share or feed URL)."""

    DEFAULT = r"C:\packages\acapilot"
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, current: str = "", reason: str = "") -> None:
        super().__init__()
        self.current, self.reason = current, reason

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(Text("Where are acapilot packages kept?", style=f"bold {C_LABEL}"))
            if self.reason:
                yield Static(Text(self.reason, style="yellow"))
            yield Static(Text("The folder that holds acapilot.X.Y.Z.nupkg files (install.ps1 puts them there), a "
                             "network share such as \\\\fileserver\\tools\\acapilot, or your feed URL. "
                             "acapilot checks it for new versions when you press U.", style="dim"))
            yield Input(value=self.current or self.DEFAULT, id="package-folder")
            yield Static("", id="package-folder-error")
            yield Label(Text("enter save   esc cancel", style="dim"))

    def on_mount(self) -> None:
        self.query_one("#package-folder", Input).focus()

    @on(Input.Submitted, "#package-folder")
    def save(self, event: Input.Submitted) -> None:
        from ..updates import valid_source
        value = event.value.strip().strip('"').rstrip("\\")
        if not value or not valid_source(value) or "'" in value:
            self.query_one("#package-folder-error", Static).update(
                Text("That is not a usable folder or URL (no quotes, $, ;, | or < >).", style="red"))
            return
        self.dismiss(value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class FilterScreen(ModalScreen[dict | None]):
    """Quick filters, like the Container Apps portal's filter pills: status, environment type and region."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    FIELDS = (("status", "Status"), ("env_type", "Environment type"), ("region", "Region"))

    def __init__(self, choices: dict[str, list[tuple[str, str]]], current: dict[str, str]) -> None:
        super().__init__()
        self.choices, self.current = choices, current

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(Text("Filters", style=f"bold {C_LABEL}"))
            for key, label in self.FIELDS:
                yield Label(label)
                options = [("All", "")] + self.choices.get(key, [])
                value = self.current.get(key, "")
                yield Select(options, value=value if value in {v for _, v in options} else "",
                             allow_blank=False, id=f"filter-{key}")
            yield Label(Text("↑/↓ choose   tab next   enter apply   c clear all   esc cancel", style="dim"))
            with Horizontal():
                yield Button("Apply", variant="primary", id="filter-apply")
                yield Button("Clear all", id="filter-clear")
                yield Button("Cancel", id="filter-cancel")

    def _values(self) -> dict[str, str]:
        return {key: str(self.query_one(f"#filter-{key}", Select).value or "") for key, _ in self.FIELDS}

    @on(Button.Pressed, "#filter-apply")
    def apply(self) -> None:
        self.dismiss(self._values())

    @on(Button.Pressed, "#filter-clear")
    def clear(self) -> None:
        self.dismiss({key: "" for key, _ in self.FIELDS})

    @on(Button.Pressed, "#filter-cancel")
    def action_cancel(self) -> None:
        self.dismiss(None)

    def key_enter(self) -> None:
        self.apply()

    def key_c(self) -> None:
        self.clear()
