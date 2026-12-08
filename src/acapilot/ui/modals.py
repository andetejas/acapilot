"""Confirmation dialog and the ? help screen."""
from __future__ import annotations

import time

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Label, OptionList, Select, Static
from textual.widgets.option_list import Option

from .. import envedit
from ..branding import C_ACTION, C_KEY, C_LABEL, C_SCOPE


class HelpScreen(ModalScreen):
    BINDINGS = [Binding("escape,q,question_mark", "app.pop_screen", "Back")]

    SECTIONS = (
        ("Apps list", (("enter", "open app"), ("w", "why is it failing? (diagnosis)"),
                       ("c", "compare with the same app in another environment"),
                       ("D", "what changed? newest revision against the last healthy one"),
                       ("B", "copy an evidence bundle for the selected app (ticket or hand-off)"),
                      ("m", "metrics (1h/6h/24h) and who changed the app"), ("d", "describe"),
                       ("l", "logs"),
                       ("x", "shell in a new terminal tab"), ("X", "shell in this terminal"),
                       ("R", "restart the active revision; asks first"),
                       ("T", "stop the app (stopped apps: start it); asks first"),
                       ("/", "search by app, environment, status, image or region"),
                       ("ctrl+p", "search apps and app actions"),
                       ("ctrl+t", "change the colour theme (also :theme NAME)"), ("click headers / s", "sort rows"),
                       ("s / S", "cycle sort field / reverse sort order"),
                       ("f", "filters: status, environment type, region"), ("F", "clear search and filters"),
                       ("v", "show / hide the preview panel"),
                       (":", "command line (tab completes): logs|why|metrics|describe|compare|diff|start|stop <app>, "
                              "theme NAME, env <x>, sub <x>, problems, unpinned, all, help, quit"),
                       ("1-9 / 0", "jump to environment / all"), ("e", "cycle environment"),
                       ("g", "switch subscription"), ("L", "Azure login"),
                       ("K", "Azure logout"),
                       ("U", "check for / install a new version"),
                       ("p", "problems only (not UP, IDLE or DEPLOYING)"), ("o", "open in Azure portal"),
                       ("u", "open app URL"),
                       ("r", "refresh now"), ("n", "recent notifications"), ("?", "this help"), ("q", "quit"))),
        ("Motions", (("j / k", "down / up one row or line (tables, logs, scroll views)"),
                     ("ctrl+d / ctrl+u", "half a page down / up"), ("G / Home", "last / first row or line"),
                     ("", "motions are off while a text box has focus"))),
        ("App detail", (("enter / l", "logs for the selected replica"), ("w", "why is it failing?"),
                        ("d", "describe this revision"),
                        ("D", "what changed? this revision against the one before it (none selected: newest "
                              "against the last healthy)"),
                        ("x / X", "shell: new tab / here"), ("R", "restart revision"),
                        ("T", "stop the whole app (stopped apps: start it)"),
                        ("B", "copy an evidence bundle: state, what changed, findings, recent log"),
                        ("m", "metrics (1h/6h/24h) and who changed the app"),
                        ("a", "show inactive revisions too"), ("o", "open in Azure portal"), ("u", "open app URL"),
                        ("n", "recent notifications"), ("r", "refresh"), ("esc", "back"))),
        ("Why failing?", (("l", "logs of the container behind the top finding"),
                          ("A", "ask the configured AI provider to explain sanitized evidence (optional)"),
                          ("y", "copy the report for a ticket or chat"), ("r", "check again"), ("esc", "back"))),
        ("Metrics", (("1 / 2 / 3", "last hour / 6 hours / 24 hours"), ("r", "read again"), ("esc", "back"))),
        ("Compare", (("a", "show every item / only differences"), ("s", "swap sides"),
                     ("y", "copy the differences for a ticket or chat"), ("r", "read both apps again"),
                     ("esc", "back"))),
        ("Revision diff", (("t", "rank the differences: most suspicious first, with the reasons"),
                           ("a", "show every item / only differences"), ("s", "swap sides"),
                           ("[ / ]", "compare with an older / newer revision"),
                           ("y", "copy the differences for a ticket or chat"), ("r", "read again"), ("esc", "back"))),
        ("Describe", (("1-7", "overview, service, containers, env, secrets, scale, json"),
                      ("s", "show / hide secret values"), ("y", "copy selected value"),
                      ("e", "edit the selected plain env var (tab 4; secret references are not editable)"),
                      ("a", "add an env var to the selected container (tab 4)"),
                      ("ctrl+z", "revert the last env change of this screen"),
                      ("r", "refresh"), ("esc", "back"))),
        ("Logs", (("drag + ctrl+c", "select and copy lines"), ("y", "copy all visible lines (not masked)"),
                  ("Y", "copy as markdown for a chat, secrets masked"),
                  ("s", "save to file"), ("m", "insert a stream marker"),
                  ("/", "search: text or re:regex; &text keeps only matching lines; esc closes the box"),
                  ("n / N", "next / previous match"),
                  ("1 2 3 4", "ALL / ERR / WARN / INFO (or click the chips)"),
                  ("a", "app output + system events / app only / system only"), ("e", "errors only"),
                  ("t", "jump to a time, HH:MM in IST"), ("J", "show JSON lines as readable text"),
                  ("w", "wrap long lines"),
                  ("f", "pause / follow"), ("End / G", "jump to the end and follow"),
                  ("c", "clear"), ("esc", "back"))),
        ("General", (("z", "zoom: hide header and preview for more rows (z or esc restores)"),)),
    )

    def __init__(self, section: str = "") -> None:
        super().__init__()
        self.section = section
        self._section_line = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="help"):
            yield Static(Text("ACAPILOT help", style=f"bold {C_LABEL}"))
            with VerticalScroll(id="help-scroll"):
                yield Static(self._body())
            yield Static(Text("esc / q to close", style="dim"))

    def on_mount(self) -> None:
        if self.section:
            line = self._section_line
            self.call_after_refresh(lambda: self.query_one("#help-scroll", VerticalScroll).scroll_to(
                y=max(0, line - 1), animate=False))

    def _body(self) -> Text:
        t = Text()
        for title, keys in self.SECTIONS:
            current = bool(self.section) and title == self.section
            if current:
                self._section_line = t.plain.count("\n") + 1
            t.append(f"\n{'> ' + title + '  (this screen)' if current else title}\n",
                     style=f"bold reverse {C_SCOPE}" if current else f"bold {C_SCOPE}")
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


class EnvEditScreen(ModalScreen[tuple[str, str] | None]):
    """Edit or add one plain environment variable. Returns (name, value) or None."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, container: str, name: str = "", value: str = "", editing: bool = False,
                 taken: set[str] | None = None) -> None:
        super().__init__()
        self.container, self.var_name, self.var_value, self.editing = container, name, value, editing
        self.taken = taken or set()

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(Text(f"{'Edit' if self.editing else 'Add'} environment variable ({self.container})",
                              style=f"bold {C_LABEL}"))
            yield Label("Name")
            yield Input(value=self.var_name, id="env-name", disabled=self.editing)
            yield Label("Value")
            yield Input(value=self.var_value, id="env-value")
            yield Static("", id="env-error")
            yield Static("", id="env-warning")
            yield Label(Text("enter next / review   esc cancel", style="dim"))

    def on_mount(self) -> None:
        self.query_one("#env-value" if self.editing else "#env-name", Input).focus()
        self._warn()

    def _warn(self) -> None:
        name = self.query_one("#env-name", Input).value.strip()
        value = self.query_one("#env-value", Input).value
        text = "This looks like a secret. Prefer a secret reference." if envedit.secret_looking(name, value) else ""
        self.query_one("#env-warning", Static).update(Text(text, style="yellow"))

    @on(Input.Changed)
    def _changed(self) -> None:
        self._warn()
        self.query_one("#env-error", Static).update("")

    @on(Input.Submitted, "#env-name")
    def _name_done(self) -> None:
        self.query_one("#env-value", Input).focus()

    @on(Input.Submitted, "#env-value")
    def _submit(self) -> None:
        try:
            name = envedit.validate_name(self.query_one("#env-name", Input).value)
            value = envedit.validate_value(self.query_one("#env-value", Input).value)
            if not self.editing and name in self.taken:
                raise envedit.EnvEditError(f"{name} already exists; edit it instead.")
        except envedit.EnvEditError as exc:
            self.query_one("#env-error", Static).update(Text(str(exc), style="bold red"))
            return
        self.dismiss((name, value))

    def action_cancel(self) -> None:
        self.dismiss(None)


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


class ThemeScreen(ModalScreen[str | None]):
    """Choose a colour theme. Each row shows its name and a few of its colours."""

    BINDINGS = [Binding("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    ThemeScreen { align: center middle; }
    ThemeScreen #dialog { width: 64; height: auto; max-height: 90%; padding: 1 2; border: round $primary;
                          background: $surface; }
    ThemeScreen OptionList { height: auto; max-height: 14; margin: 1 0; }
    """

    def __init__(self, current: str) -> None:
        super().__init__()
        self.current = current

    def _row(self, name: str) -> Text:
        from .. import branding
        colours = {**branding.DEFAULT_COLOURS, **{branding.THEME_KEYS[k]: v for k, v in branding.PRESETS[name].items()}}
        row = Text(f"{'●' if name == self.current else ' '} {name:<14}")
        for attr in ("C_OK", "C_ALERT", "C_WARN", "C_KEY", "C_SCOPE", "C_APP"):
            row.append("██ ", style=colours[attr])
        return row

    def compose(self) -> ComposeResult:
        from .. import branding
        with Vertical(id="dialog"):
            yield Static(Text("Theme", style=f"bold {C_LABEL}"))
            yield OptionList(*[Option(self._row(name), id=name) for name in branding.PRESETS], id="themes")
            yield Label(Text("↑/↓ choose   enter apply   esc cancel. The screen redraws and your place is kept.",
                             style="dim"))

    def on_mount(self) -> None:
        from .. import branding
        options = self.query_one("#themes", OptionList)
        options.highlighted = list(branding.PRESETS).index(self.current) if self.current in branding.PRESETS else 0
        options.focus()

    @on(OptionList.OptionSelected, "#themes")
    def chosen(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_cancel(self) -> None:
        self.dismiss(None)


class NotificationsScreen(ModalScreen):
    """The last notifications, newest first. Repeats within 30 s are counted, not listed again."""

    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("c", "clear", "Clear"),
        Binding("y", "copy", "Copy"),
    ]
    DEFAULT_CSS = """
    NotificationsScreen { align: center middle; }
    #notices { width: 110; height: 80%; padding: 1 2; border: round $primary; background: $surface; }
    #notice-table { height: 1fr; }
    """

    def compose(self) -> ComposeResult:
        with Vertical(id="notices"):
            yield Static(Text("Notifications", style=f"bold {C_LABEL}"))
            yield DataTable(id="notice-table", cursor_type="row")
            yield Static(Text("c clear   y copy   esc close", style="dim"), id="notice-hint")

    def on_mount(self) -> None:
        table = self.query_one("#notice-table", DataTable)
        table.add_column("TIME", width=8)
        table.add_column("LEVEL", width=7)
        table.add_column("MESSAGE")
        table.focus()
        self._fill()

    @staticmethod
    def format_entry(entry) -> str:
        text = " ".join(entry.text.split())
        head = f"{entry.title}: " if entry.title else ""
        suffix = f" (x{entry.count})" if entry.count > 1 else ""
        return f"{head}{text}{suffix}"

    def _entries(self) -> list:
        with self.app._notify_lock:
            return list(reversed(self.app.notification_history))

    def _fill(self) -> None:
        table = self.query_one("#notice-table", DataTable)
        table.clear()
        entries = self._entries()
        for entry in entries:
            level = {"information": "info"}.get(entry.severity, entry.severity)
            style = {"error": "red", "warning": "yellow"}.get(level, "")
            table.add_row(time.strftime("%H:%M:%S", time.localtime(entry.when)), Text(level, style=style),
                          Text(self.format_entry(entry)))
        if not entries:
            table.add_row("", "", Text("Nothing yet.", style="dim"))

    def action_clear(self) -> None:
        with self.app._notify_lock:
            self.app.notification_history.clear()
        self._fill()

    def action_copy(self) -> None:
        lines = [f"{time.strftime('%H:%M:%S', time.localtime(e.when))} {e.severity} {self.format_entry(e)}"
                 for e in self._entries()]
        if not lines:
            return
        self.app.copy_to_clipboard("\n".join(lines))
