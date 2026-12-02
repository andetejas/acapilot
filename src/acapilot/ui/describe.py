"""Describe an app: overview, ingress, containers, env vars, secrets, scale, JSON."""
from __future__ import annotations

import copy
import inspect
import json

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container, VerticalScroll
from textual.widgets import DataTable, Label, Static, TabbedContent, TabPane, TextArea

from .. import azure as azure_module
from .. import envedit
from ..branding import C_ALERT, C_LABEL, C_OK, C_SCOPE
from ..constants import STYLE
from ..imagepin import pin_issue
from ..models import AppInfo
from ..util import _p, is_prod, short_image
from .chrome import K9sScreen
from .modals import ConfirmScreen, EnvEditScreen

MASK = "••••••••"


def _kv(t: Text, key: str, value, style: str = "") -> None:
    t.append(f"{key:<24}", style="bold")
    t.append(f"{value if value not in (None, '', []) else '-'}\n", style=style)


def _probe_summary(p: dict) -> str:
    kind = p.get("type", "Probe")
    if http := p.get("httpGet"):
        target = f"HTTP {http.get('path', '/')} :{http.get('port', '?')}"
    elif tcp := p.get("tcpSocket"):
        target = f"TCP :{tcp.get('port', '?')}"
    elif grpc := p.get("grpc"):
        target = f"gRPC :{grpc.get('port', '?')}"
    else:
        target = "?"
    return f"{kind} {target}"


def _scale_rule(rule: dict) -> tuple[str, str, str, str]:
    kind = next((k for k in rule if k != "name"), "?")
    spec = rule.get(kind) or {}
    if kind == "custom":
        kind = f"custom/{spec.get('type', '?')}"
    meta = ", ".join(f"{k}={v}" for k, v in (spec.get("metadata") or {}).items())
    auth = ", ".join(f"{a.get('triggerParameter')}←secret:{a.get('secretRef')}" for a in spec.get("auth") or [])
    if spec.get("identity"):
        auth = ", ".join(x for x in (auth, f"identity:{spec['identity']}") if x)
    return rule.get("name", "-"), kind, meta or "-", auth or "-"


class DescribeScreen(K9sScreen):
    HINTS = (("1-7", "Switch tab"), ("s", "Show/hide secrets"), ("y", "Copy value"),
             ("r", "Refresh"), ("esc", "Back"))
    ENV_HINTS = (("1-7", "Switch tab"), ("e", "Edit env"), ("s", "Secrets"), ("y", "Copy value"),
                 ("r", "Refresh"), ("esc", "Back"))
    HELP_SECTION = "Describe"
    BINDINGS = [
        Binding("escape", "back", "Back"),
        Binding("s", "reveal", "Show/hide secrets", priority=True),
        Binding("y", "copy_value", "Copy value", priority=True),
        Binding("r", "reload", "Refresh", priority=True),
        Binding("e", "env_edit", "Edit env var", show=False, priority=True),
        Binding("a", "env_add", "Add env var", show=False, priority=True),
        Binding("ctrl+z", "env_undo", "Undo env change", show=False, priority=True),
        *[Binding(str(i), f"tab('{tab}')", tab.title(), show=False, priority=True)
          for i, tab in enumerate(("overview", "service", "containers", "env", "secrets", "scale", "json"), 1)],
    ]

    def __init__(self, target: AppInfo, revision: dict | None = None) -> None:
        super().__init__()
        self.target, self.revision = target, revision
        self.data: dict | None = None
        self.secret_values: dict[str, str] | None = None
        self.copyable: dict[str, str | None] = {}
        self.containers: list[tuple[str, dict]] = []
        self.prev_env: tuple[str, list[dict]] | None = None   # (container, env list before the last change)
        self._saving = False   # an env change is being written: no second save may start until it is done

    def compose(self) -> ComposeResult:
        yield from self.chrome()
        yield Static(id="crumbs")
        with Container(id="frame"):
            with TabbedContent(id="tabs"):
                with TabPane("1 Overview", id="overview"):
                    with VerticalScroll():
                        yield Static(id="ov")
                with TabPane("2 Service / ingress", id="service"):
                    with VerticalScroll():
                        yield Static(id="svc")
                        yield Label(Text("Traffic split", style="bold"))
                        yield DataTable(id="traffic", cursor_type="row")
                with TabPane("3 Containers", id="containers"):
                    yield DataTable(id="ctrs", cursor_type="row", zebra_stripes=True)
                    with VerticalScroll(id="ctr_scroll"):
                        yield Static(id="ctr_detail")
                with TabPane("4 Env vars", id="env"):
                    yield DataTable(id="envs", cursor_type="row", zebra_stripes=True)
                with TabPane("5 Secrets", id="secrets"):
                    yield DataTable(id="secs", cursor_type="row", zebra_stripes=True)
                with TabPane("6 Scale", id="scale"):
                    yield Static(id="scale_info")
                    yield DataTable(id="rules", cursor_type="row")
                with TabPane("7 JSON", id="json"):
                    yield TextArea("", read_only=True, id="raw", show_line_numbers=True)
        yield from self.footer()

    def on_mount(self) -> None:
        cols = {"traffic": ("REVISION", "LABEL", "WEIGHT", "LATEST"),
                "ctrs": ("KIND", "NAME", "IMAGE", "CPU", "MEMORY", "PROBES", "MOUNTS"),
                "envs": ("CONTAINER", "NAME", "VALUE", "SOURCE"),
                "secs": ("NAME", "TYPE", "KEY VAULT / SOURCE", "IDENTITY", "USED BY", "VALUE"),
                "rules": ("NAME", "TYPE", "METADATA", "AUTH")}
        for table_id, labels in cols.items():
            table = self.query_one(f"#{table_id}", DataTable)
            for label in labels:
                table.add_column(label, key=label)
        self.refresh_chrome()
        self.set_crumbs(["apps", self.target.env, self.target.name, "describe"])
        self.set_frame("describe", self.target.name)
        for box in ("#ov", "#svc", "#scale_info"):
            self.query_one(box, Static).update(Text("reading...", style="dim"))
        self._crumbs("reading app configuration... (esc cancels)")
        self.load()

    @property
    def CRUMBS(self):
        return ["apps", self.target.env, self.target.name, "describe"]

    def info_rows(self):
        a = self.target
        return [("Subscription", self.app.context_for(a), ""),
                ("Environment", a.env, f"bold {C_SCOPE}"),
                ("App", a.name, ""),
                ("Status", a.status, STYLE.get(a.status, "")),
                ("Image", short_image(a.image) + (" ! not pinned" if pin_issue(a.image) else ""),
                 "yellow" if pin_issue(a.image) else ""),
                ("Template", self.revision["name"] if self.revision else "latest", "dim"),
                ("Secrets", "VISIBLE" if self.secret_values is not None else "hidden",
                 f"bold black on {C_ALERT}" if self.secret_values is not None else f"bold {C_OK}")]

    def _crumbs(self, note: str = "") -> None:
        t = Text("1-7 switch tab · s show/hide secret values · y copy selected value", style="dim")
        if self._saving and not note:
            note = "saving..."
        if note:
            t.append(f"   {note}", style=C_LABEL)
        self.query_one("#crumbs", Static).update(t)
        self.refresh_chrome()

    @work(thread=True, exclusive=True, group="describe", exit_on_error=False)
    def load(self) -> None:
        try:
            data = self.app.az.app(self.target.id)
        except Exception as exc:
            self.call_ui(self._crumbs, f"could not load app: {exc}")
            return
        self.call_ui(self._fill, data)

    # ---- filling tabs
    def _fill(self, data: dict) -> None:
        data = copy.deepcopy(data)   # never share objects with the backend: edits compare against this snapshot
        self.data = data
        props = data.get("properties") or {}
        conf = props.get("configuration") or {}
        tmpl = (_p(self.revision, "template") if self.revision else None) or props.get("template") or {}
        self._fill_overview(data, props, conf)
        self._fill_service(props, conf)
        self._fill_containers(tmpl)
        self._fill_env_and_secrets()
        self._fill_scale(tmpl)
        self.query_one("#raw", TextArea).load_text(json.dumps(data, indent=2))
        self._crumbs()

    def _fill_overview(self, data, props, conf) -> None:
        a, t = self.target, Text()
        _kv(t, "Name", data.get("name"))
        t.append(f"{'Status':<24}", style="bold")
        t.append(f"{a.status}\n", style=STYLE.get(a.status, ""))
        _kv(t, "Environment", a.env)
        _kv(t, "Resource group", a.rg)
        _kv(t, "Subscription", a.sub)
        _kv(t, "Location", data.get("location"))
        _kv(t, "Workload profile", props.get("workloadProfileName"))
        _kv(t, "Revision mode", conf.get("activeRevisionsMode"))
        _kv(t, "Running status", props.get("runningStatus"))
        _kv(t, "Provisioning", props.get("provisioningState"))
        _kv(t, "Latest revision", props.get("latestRevisionName"))
        ready = props.get("latestReadyRevisionName")
        _kv(t, "Latest ready revision", ready,
            "bold yellow" if ready and ready != props.get("latestRevisionName") else "")
        ident = data.get("identity") or {}
        ids = [k.rsplit("/", 1)[-1] for k in (ident.get("userAssignedIdentities") or {})]
        _kv(t, "Managed identity", " + ".join(x for x in (ident.get("type"), ", ".join(ids)) if x) or "None")
        regs = [f"{r.get('server')} via {r.get('identity') or r.get('username') or '?'}"
                for r in conf.get("registries") or []]
        _kv(t, "Registries", "; ".join(regs))
        dapr = conf.get("dapr") or {}
        dapr_text = (f"enabled · appId {dapr.get('appId')} · port {dapr.get('appPort')}"
                     f" · {dapr.get('appProtocol')}") if dapr.get("enabled") else "disabled"
        _kv(t, "Dapr", dapr_text)
        sysd = data.get("systemData") or {}
        _kv(t, "Created", f"{sysd.get('createdAt', '-')} by {sysd.get('createdBy', '-')}")
        _kv(t, "Last modified", f"{sysd.get('lastModifiedAt', '-')} by {sysd.get('lastModifiedBy', '-')}", "cyan")
        ips = props.get("outboundIpAddresses") or []
        _kv(t, "Outbound IPs", ", ".join(ips[:4]) + (f" (+{len(ips) - 4} more)" if len(ips) > 4 else ""))
        _kv(t, "Portal", f"https://portal.azure.com/#resource{a.id}", "dim")
        self.query_one("#ov", Static).update(t)

    def _fill_service(self, props, conf) -> None:
        ing, t = conf.get("ingress"), Text()
        table = self.query_one("#traffic", DataTable)
        table.clear()
        self.copyable.pop("service", None)
        if not ing:
            t.append("Ingress is disabled.\n", style="bold yellow")
            t.append("No HTTP/TCP endpoint: nothing can call this app. Typical for background workers "
                     "and queue processors.\n")
            self.query_one("#svc", Static).update(t)
            return
        external = ing.get("external")
        _kv(t, "Exposure", "External: reachable from the internet (subject to VNet / IP rules)" if external
            else "Internal: only reachable inside the "
                 "environment / VNet", "bold green" if not external else "bold yellow")
        url = f"https://{ing.get('fqdn')}" if ing.get("fqdn") else ""
        self.copyable["service"] = url or None
        _kv(t, "URL", url, "cyan")
        _kv(t, "In-environment address", f"http://{self.target.name}  (other apps in {self.target.env} can call this)")
        _kv(t, "Target port", ing.get("targetPort"))
        if ing.get("exposedPort"):
            _kv(t, "Exposed port", ing.get("exposedPort"))
        _kv(t, "Transport", ing.get("transport"))
        _kv(t, "Allow insecure (HTTP)", ing.get("allowInsecure"))
        _kv(t, "Client certificates", ing.get("clientCertificateMode"))
        _kv(t, "Sticky sessions", (ing.get("stickySessions") or {}).get("affinity"))
        for m in ing.get("additionalPortMappings") or []:
            _kv(t, "Extra port", f"{m.get('targetPort')} → {m.get('exposedPort')} external={m.get('external')}")
        cors = ing.get("corsPolicy") or {}
        _kv(t, "CORS allowed origins", ", ".join(cors.get("allowedOrigins") or []))
        for r in ing.get("ipSecurityRestrictions") or []:
            _kv(t, "IP restriction", f"{r.get('action')} {r.get('name')} {r.get('ipAddressRange')}",
                "green" if r.get("action") == "Allow" else "red")
        if not ing.get("ipSecurityRestrictions"):
            _kv(t, "IP restrictions", "none")
        for d in ing.get("customDomains") or []:
            _kv(t, "Custom domain", f"{d.get('name')} ({d.get('bindingType')})")
        self.query_one("#svc", Static).update(t)
        for w in ing.get("traffic") or []:
            rev = w.get("revisionName") or (f"latest ({props.get('latestReadyRevisionName')})"
                                             if w.get("latestRevision") else "-")
            table.add_row(rev, w.get("label") or "-", f"{w.get('weight', 0)}%",
                          "yes" if w.get("latestRevision") else "no")

    def _fill_containers(self, tmpl) -> None:
        table = self.query_one("#ctrs", DataTable)
        table.clear()
        self.containers = [("init", c) for c in tmpl.get("initContainers") or []] + \
                          [("app", c) for c in tmpl.get("containers") or []]
        self.volumes = {v.get("name"): v for v in tmpl.get("volumes") or []}
        for i, (kind, c) in enumerate(self.containers):
            res = c.get("resources") or {}
            loose = pin_issue(c.get("image"))   # :latest or no tag
            image = Text(c.get("image", "-") + (" !" if loose else ""), style="yellow" if loose else "cyan")
            table.add_row(kind, c.get("name", "-"), image,
                          str(res.get("cpu", "-")), str(res.get("memory", "-")),
                          ", ".join(_probe_summary(p) for p in c.get("probes") or []) or "none",
                          str(len(c.get("volumeMounts") or [])), key=f"ctr|{i}")
            self.copyable[f"ctr|{i}"] = c.get("image")
        self._show_container(0)

    def _show_container(self, index: int) -> None:
        if not self.containers:
            self.query_one("#ctr_detail", Static).update(Text("No containers in template", style="dim"))
            return
        kind, c = self.containers[index]
        t = Text()
        t.append(f"{c.get('name')} ({kind} container)\n", style="bold")
        _kv(t, "Image", c.get("image"), "cyan")
        _kv(t, "Command", " ".join(c.get("command") or []))
        _kv(t, "Args", " ".join(c.get("args") or []))
        res = c.get("resources") or {}
        _kv(t, "Resources", f"cpu {res.get('cpu', '-')} · memory {res.get('memory', '-')}"
            + (f" · ephemeral {res.get('ephemeralStorage')}" if res.get("ephemeralStorage") else ""))
        _kv(t, "Env vars", f"{len(c.get('env') or [])} (tab 4)")
        for p in c.get("probes") or []:
            timing = ", ".join(f"{k}={p[k]}" for k in ("initialDelaySeconds", "periodSeconds", "timeoutSeconds",
                                                       "failureThreshold") if k in p)
            _kv(t, "Probe", f"{_probe_summary(p)}  {timing}")
        if not c.get("probes"):
            _kv(t, "Probes", "none (ACA defaults apply)", "yellow")
        for m in c.get("volumeMounts") or []:
            vol = self.volumes.get(m.get("volumeName"), {})
            _kv(t, "Volume mount", f"{m.get('mountPath')} ← {m.get('volumeName')} "
                                   f"({vol.get('storageType', '?')} {vol.get('storageName', '')})".strip())
        self.query_one("#ctr_detail", Static).update(t)

    @on(DataTable.RowHighlighted, "#ctrs")
    def _ctr_highlighted(self, event: DataTable.RowHighlighted) -> None:
        key = event.row_key.value or ""
        if key.startswith("ctr|"):
            self._show_container(int(key.split("|")[1]))

    def _fill_env_and_secrets(self) -> None:
        if not self.data:
            return
        props = self.data.get("properties") or {}
        conf = props.get("configuration") or {}
        revealed = self.secret_values
        envs = self.query_one("#envs", DataTable)
        keep_env = envs.cursor_row
        envs.clear()
        used_by: dict[str, list[str]] = {}
        for i, (_kind, c) in enumerate(self.containers):
            for j, e in enumerate(c.get("env") or []):
                key = f"env|{i}|{j}"
                if ref := e.get("secretRef"):
                    used_by.setdefault(ref, []).append(e.get("name"))
                    if revealed is None:
                        value, self.copyable[key] = Text(MASK, style="dim"), None
                    else:
                        raw = revealed.get(ref)
                        value = Text(raw if raw is not None else "(not returned)", style="bold red")
                        self.copyable[key] = raw
                    source = Text(f"secret: {ref}", style="yellow")
                else:
                    raw = e.get("value", "")
                    value, source, self.copyable[key] = raw, Text("plain value", style="dim"), raw
                envs.add_row(c.get("name", "-"), e.get("name", "-"), value, source, key=key)
        if not envs.row_count:
            envs.add_row("-", Text("no environment variables", style="dim"), "", "")
        envs.move_cursor(row=min(keep_env, max(envs.row_count - 1, 0)))

        secs = self.query_one("#secs", DataTable)
        keep_sec = secs.cursor_row
        secs.clear()
        for s in conf.get("secrets") or []:
            name, key = s.get("name", "-"), f"sec|{s.get('name')}"
            kv = s.get("keyVaultUrl")
            if revealed is None:
                value, self.copyable[key] = Text(MASK, style="dim"), None
            else:
                raw = revealed.get(name)
                value = Text(raw if raw is not None else "(not returned)", style="bold red")
                self.copyable[key] = raw
            secs.add_row(name, "Key Vault reference" if kv else "stored in app",
                         Text(kv, style="cyan") if kv else "-", s.get("identity") or "-",
                         ", ".join(used_by.get(name, [])) or Text("not used by env vars", style="dim"),
                         value, key=key)
        if not secs.row_count:
            secs.add_row(Text("no secrets", style="dim"), "", "", "", "", "")
        secs.move_cursor(row=min(keep_sec, max(secs.row_count - 1, 0)))

    def _fill_scale(self, tmpl) -> None:
        scale, t = tmpl.get("scale") or {}, Text()
        _kv(t, "Min replicas", scale.get("minReplicas", 0),
            "yellow" if not scale.get("minReplicas") else "")
        if not scale.get("minReplicas"):
            t.append("  ↳ can scale to zero: first request after idle is slow (cold start)\n", style="dim")
        _kv(t, "Max replicas", scale.get("maxReplicas", 10))
        if "cooldownPeriod" in scale:
            _kv(t, "Cooldown period (s)", scale.get("cooldownPeriod"))
        if "pollingInterval" in scale:
            _kv(t, "Polling interval (s)", scale.get("pollingInterval"))
        self.query_one("#scale_info", Static).update(t)
        rules = self.query_one("#rules", DataTable)
        rules.clear()
        for rule in scale.get("rules") or []:
            rules.add_row(*_scale_rule(rule))
        if not rules.row_count:
            rules.add_row(Text("no scale rules (default HTTP scaling)", style="dim"), "", "", "")

    # ---- actions
    @on(TabbedContent.TabActivated, "#tabs")
    def _tab_changed(self, event: TabbedContent.TabActivated) -> None:
        self.HINTS = self.ENV_HINTS if event.pane.id == "env" else type(self).HINTS
        self.refresh_chrome()

    def action_tab(self, tab: str) -> None:
        self.query_one("#tabs", TabbedContent).active = tab
        focus = {"env": "#envs", "secrets": "#secs", "containers": "#ctrs", "json": "#raw"}.get(tab)
        if focus:
            self.query_one(focus).focus()

    def action_reload(self) -> None:
        self._crumbs("refreshing…")
        self.load()

    def action_reveal(self) -> None:
        if not self.app.config.show_secrets:
            self.app.notify("Showing secret values is disabled in your config (show_secrets = false).",
                            severity="warning", timeout=8)
            return
        if self.secret_values is not None:
            self.secret_values = None
            self._fill_env_and_secrets()
            self._crumbs()
            return
        if not self.app.guard(self.target.env, "showing secret values", resource=self.target.id):
            return
        warning = (f"\n\n⚠  {self.target.env} looks like PRODUCTION." if is_prod(self.target.env) else "")
        message = (f"Show secret values for {self.target.name} ({self.target.env}) on screen?"
                   f"{warning}\n\nMake sure nobody is watching your screen or recording it.")

        def answered(ok: bool | None) -> None:
            if ok:
                event_id = self.app.audit_intent(self.target.id, "secret_read", env=self.target.env,
                                                 notify=self.call_ui)
                if event_id:
                    self._load_secrets(event_id)
        self.app.push_screen(ConfirmScreen(message), answered)

    @work(thread=True, exit_on_error=False)
    def _load_secrets(self, event_id: str) -> None:
        try:
            values = self.app.az.list_secrets(self.target.id)
        except Exception as exc:
            self.app.audit_outcome(event_id, self.target.id, "secret_read", "failed", notify=self.call_ui)
            hint = " (needs Microsoft.App/containerApps/listSecrets/action, e.g. Contributor)" \
                if "403" in str(exc) or "Authorization" in str(exc) else ""
            self.call_ui(self.app.notify, f"Could not read secrets: {exc}{hint}",
                                      severity="error", timeout=15)
            return

        self.app.audit_outcome(event_id, self.target.id, "secret_read", "succeeded", notify=self.call_ui)

        def apply() -> None:
            self.secret_values = values
            self._fill_env_and_secrets()
            self._crumbs()
        self.call_ui(apply)

    def on_unmount(self) -> None:
        self.secret_values = None  # never keep secret values around after leaving the screen

    def action_copy_value(self) -> None:
        tab = self.query_one("#tabs", TabbedContent).active
        if tab == "json":
            raw = self.query_one("#raw", TextArea)
            text = raw.selected_text or raw.text
            self.app.copy_text(text, "selected JSON" if raw.selected_text else "full JSON")
            return
        if tab == "service":
            if url := self.copyable.get("service"):
                self.app.copy_text(url, "URL")
            else:
                self.app.notify("No URL: ingress is disabled", severity="warning")
            return
        table_id = {"env": "#envs", "secrets": "#secs", "containers": "#ctrs"}.get(tab)
        if not table_id:
            self.app.notify("Nothing to copy on this tab (use the JSON tab)", severity="warning")
            return
        table = self.query_one(table_id, DataTable)
        if not table.row_count:
            return
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value or ""
        if key not in self.copyable:
            return
        value = self.copyable[key]
        if value is None:
            self.app.notify("Secret values are hidden. Press s to show them first.", severity="warning")
            return
        label = {"#envs": "env var value", "#secs": "secret value", "#ctrs": "image"}[table_id]
        self.app.copy_text(value, label)

    # ---- editing environment variables (plain values only; every change is reviewed and creates a revision)
    def _app_containers(self) -> list[dict]:
        return [c for kind, c in self.containers if kind == "app"]

    def _busy_saving(self) -> bool:
        """True (and says so) while the previous env change is still being written."""
        if self._saving:
            self.app.notify("Saving the previous change...", severity="warning")
        return self._saving

    def _template_containers(self, data: dict | None) -> list[dict]:
        return copy.deepcopy(((data or {}).get("properties") or {}).get("template") or {}).get("containers") or []

    def _env_ready(self) -> bool:
        """Common checks before any env change starts: right tab, loaded data, latest configuration, guard."""
        if self._busy_saving():
            return False
        if self.query_one("#tabs", TabbedContent).active != "env":
            self.app.notify("Open the Env vars tab (4) first.", severity="warning")
            return False
        if self.data is None:
            self.app.notify("Still reading the app configuration; try again in a moment.", severity="warning")
            return False
        if self.revision:
            self.app.notify("Environment variables are edited on the app's latest configuration. Open describe "
                            "from the apps list instead of a single revision.", severity="warning", timeout=8)
            return False
        return self.app.guard(self.target.env, "editing environment variables", resource=self.target.id)

    def _selected_env_entry(self) -> tuple[str, dict] | None:
        table = self.query_one("#envs", DataTable)
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value or ""
        parts = key.split("|")
        if len(parts) != 3 or parts[0] != "env":
            return None
        kind, c = self.containers[int(parts[1])]
        if kind != "app":
            self.app.notify("Init containers cannot be edited here.", severity="warning")
            return None
        return c.get("name", ""), (c.get("env") or [])[int(parts[2])]

    def action_env_edit(self) -> None:
        if not self._env_ready():
            return
        picked = self._selected_env_entry()
        if picked is None:
            return
        container, entry = picked
        if not envedit.editable(entry):
            self.app.notify(f"{entry.get('name')} gets its value from a secret ({entry.get('secretRef')}). "
                            "Edit it in the app's secrets (tab 5), not here.", severity="warning", timeout=8)
            return
        screen = EnvEditScreen(container, entry.get("name", ""), entry.get("value", ""), editing=True)

        def answered(result: tuple[str, str] | None) -> None:
            if result:
                name, value = result
                self._review(container, lambda cs: envedit.set_value(cs, container, name, value))
        self.app.push_screen(screen, answered)

    def action_env_add(self) -> None:
        if not self._env_ready():
            return
        picked = self._selected_env_entry()
        if picked is None:
            apps = self._app_containers()
            if not apps:
                return
            container, taken = apps[0].get("name", ""), {e.get("name") for e in apps[0].get("env") or []}
        else:
            container = picked[0]
            taken = {e.get("name") for c in self._app_containers() if c.get("name") == container
                     for e in c.get("env") or []}
        screen = EnvEditScreen(container, taken=taken)

        def answered(result: tuple[str, str] | None) -> None:
            if result:
                name, value = result
                self._review(container, lambda cs: envedit.set_value(cs, container, name, value, add=True))
        self.app.push_screen(screen, answered)

    def action_env_undo(self) -> None:
        if self._busy_saving():
            return
        if self.prev_env is None:
            self.app.notify("Nothing to undo: only the last environment change of this screen can be reverted.",
                            severity="warning")
            return
        if not self.app.guard(self.target.env, "editing environment variables", resource=self.target.id):
            return
        container, previous = self.prev_env

        def build(containers: list[dict]) -> list[dict]:
            result = copy.deepcopy(containers)
            envedit.find_container(result, container)["env"] = copy.deepcopy(previous)
            return result
        self._review(container, build, revert=True)

    @staticmethod
    def _short(text: str | None, limit: int = 60) -> str:
        text = (text or "").replace("\n", " ")
        return text if len(text) <= limit else text[:limit - 3] + "..."

    def _review(self, container: str, build, revert: bool = False) -> None:
        """Show the diff for a change built from the current containers and apply it when confirmed."""
        if not self.app.guard(self.target.env, "editing environment variables", resource=self.target.id):
            return
        containers = self._app_containers()
        expected_containers = self._template_containers(self.data)   # what the review is built from, all of it
        try:
            old_env = copy.deepcopy(envedit.find_container(containers, container).get("env") or [])
            new_env = envedit.find_container(build(containers), container).get("env") or []
        except envedit.EnvEditError as exc:
            self.app.notify(str(exc), severity="error", timeout=10)
            return
        changes = envedit.diff(old_env, new_env)
        if not changes:
            self.app.notify("Nothing to change: the value is the same.", severity="warning")
            return
        lines = []
        for ch in changes:
            old, new = (self._short(envedit.mask_for_display(ch.name, v), 40) for v in (ch.old, ch.new))
            lines.append({"add": f"+ {ch.name} = {new}", "remove": f"- {ch.name} (was {old})"}.get(
                ch.kind, f"~ {ch.name}: {old} -> {new}"))
        warning = f"WARNING: {self.target.env} looks like PRODUCTION.\n\n" if is_prod(self.target.env) else ""
        message = (f"{'Revert' if revert else 'Review'} environment variables\n\n"
                   f"App:         {self.target.name}\nEnvironment: {self.target.env}\nContainer:   {container}\n\n"
                   + "\n".join(lines) + f"\n\n{warning}Azure creates a new revision; the old one keeps running in "
                   "multiple-revision mode / is replaced in single-revision mode.")

        def answered(ok: bool | None) -> None:
            if ok and not self._busy_saving():
                self._saving = True
                self._crumbs()
                self._apply_env(container, build, expected_containers, revert)
        self.app.push_screen(ConfirmScreen(message), answered)

    def _write_env(self, container: str, env: list[dict], expected_containers: list[dict]) -> None:
        """set_env with the backend's own concurrency check when it has one (expected_containers=...)."""
        set_env = self.app.az.set_env
        try:
            inspect.signature(set_env).bind(self.target.id, container, env, expected_containers=expected_containers)
        except (TypeError, ValueError):   # an older backend without the keyword: the UI-side check still ran
            set_env(self.target.id, container, env)
            return
        set_env(self.target.id, container, env, expected_containers=expected_containers)

    @work(thread=True, exclusive=True, group="envedit", exit_on_error=False)
    def _apply_env(self, container: str, build, expected_containers: list[dict], revert: bool) -> None:
        notify = self.app.notify
        uncertain = getattr(azure_module, "AzureWriteUncertain", None)
        try:
            fresh = self.app.az.app(self.target.id)   # re-read: never overwrite a change made meanwhile
            fresh_containers = self._template_containers(fresh)
            if fresh_containers != expected_containers:   # any container, not only the one being edited
                self.call_ui(self._end_save, self._changed_meanwhile, fresh, container, build, revert)
                return
            current = copy.deepcopy(envedit.find_container(fresh_containers, container).get("env") or [])
            new_env = envedit.find_container(build(fresh_containers), container).get("env") or []
            event_id = self.app.audit_intent(self.target.id, "edit_environment_variables",
                                             [change.name for change in envedit.diff(current, new_env)],
                                             env=self.target.env, notify=self.call_ui)
            if not event_id:
                self.call_ui(self._end_save, notify,
                             "Could not record change intent; environment variables were not changed.",
                             severity="error", timeout=12)
                return
            self._write_env(container, new_env, fresh_containers)
        except envedit.EnvEditError as exc:
            self.call_ui(self._end_save, notify, str(exc), severity="error", timeout=10)
            return
        except Exception as exc:
            text = str(exc)
            if uncertain is not None and isinstance(exc, uncertain):
                if "event_id" in locals():
                    self.app.audit_outcome(event_id, self.target.id, "edit_environment_variables", "uncertain",
                                           notify=self.call_ui)
                self.call_ui(self._end_save, self._uncertain)
                return
            if "event_id" in locals():
                self.app.audit_outcome(event_id, self.target.id, "edit_environment_variables", "failed",
                                       notify=self.call_ui)
            if "Changed in Azure meanwhile" in text:
                try:
                    fresh = self.app.az.app(self.target.id)
                except Exception:
                    fresh = None
                if fresh is not None:
                    self.call_ui(self._end_save, self._changed_meanwhile, fresh, container, build, revert)
                    return
            hint = (" You need the Contributor role (or write access) on this app."
                    if "403" in text or "Authorization" in text or "Forbidden" in text else "")
            self.call_ui(self._end_save, notify,
                         f"Could not save environment variables: {text}.{hint} Nothing was changed.",
                         severity="error", timeout=15)
            return
        self.app.audit_outcome(event_id, self.target.id, "edit_environment_variables", "succeeded",
                               notify=self.call_ui)
        try:
            data = self.app.az.app(self.target.id)
        except Exception:
            data = None   # saved, but the re-read failed: the screen reloads instead
        self.call_ui(self._end_save, self._saved, data, container, current, revert)

    def _end_save(self, callback, *args, **kwargs) -> None:
        """Every way out of _apply_env: the next change may start, then the outcome is shown."""
        self._saving = False
        self._crumbs()
        callback(*args, **kwargs)

    def _uncertain(self) -> None:
        self.prev_env = None   # what Azure holds now is unknown, so there is nothing safe to revert to
        self.app.notify("The change may have been applied. Re-reading the app...", severity="warning", timeout=10)
        self._crumbs("refreshing...")
        self.load()

    def _changed_meanwhile(self, fresh: dict, container: str, build, revert: bool) -> None:
        self._fill(fresh)
        self.app.notify("Changed in Azure meanwhile - reloaded", severity="warning", timeout=8)
        self._review(container, build, revert=revert)

    def _saved(self, data: dict | None, container: str, previous: list[dict], revert: bool) -> None:
        self.prev_env = None if revert else (container, previous)
        if data is None:
            self.load()
        else:
            self._fill(data)
        self.app.notify("Saved. New revision is rolling out", timeout=8)
