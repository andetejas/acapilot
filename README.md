# acapilot: a k9s-style terminal UI for Azure Container Apps

> See every Container App across all your environments, spot what's broken, tail and copy logs, inspect images, ingress, env vars and secrets, and open a shell, all from one terminal window, without clicking through the Azure portal.

```
Context:      RFC-COMMON-NPRD-02        <enter>  Open          <e>  Environment           ______
User:         user@example.com          <d>  Describe      <p>  Problems      .---.-.----.---.-.|  __  |.-----.
Environment:  rfc-compass-cae-dev           <l>  Logs          <o>  Portal        |  _  |  __|  _  ||__    ||__ --|
Apps:         19 shown / 95 total           <x>  Shell tab     <u>  App URL       |___._|____|___._||______||_____|
Replicas:     34                            </>  Filter        <r>  Refresh
Problems:     3                             <:>  Command       <?>  Help
Refresh:      30s · 09:41:12
acapilot Rev:    v0.7 · API 2024-03-01
─────────────────────────── apps(rfc-compass-cae-dev)[19] ──────────────────────────────
STATUS     ENVIRONMENT          APP                 REPLICAS  IMAGE                       ACTIVE REVISION
REV-FAIL   rfc-compass-cae-dev  customer-portal            1  customer-portal:1.0.109021  customer-portal--0000021
UNHEALTHY  rfc-compass-cae-dev  ms-saxo-adapter            1  ms-saxo-adapter:1.0.108990  ms-saxo-adapter--0000009
IDLE       rfc-compass-cae-dev  ms-card-service            0  ms-card-service:1.0.108857  ms-card-service--0000014
UP         rfc-compass-cae-dev  ms-billing-service         2  ms-billing-service:1.0.109  ms-billing-service--0000013

 1 REV-FAIL  1 UNHEALTHY  1 IDLE  16 UP     updated 09:41:12
 <apps>
```

The layout follows [k9s](https://github.com/derailed/k9s): info block on the left, key hints in the middle, logo on the right (it turns red when something is broken), a framed table titled `resource(scope)[count]`, breadcrumbs at the bottom and a green cursor row.

---

## Contents

1. [Why this exists](#1-why-this-exists)
2. [What's in the box](#2-whats-in-the-box)
3. [Quick start](#3-quick-start)
4. [Using acapilot](#4-using-acapilot)
5. [Architecture](#5-architecture)
6. [How it works](#6-how-it-works)
7. [What we built, step by step](#7-what-we-built-step-by-step)
8. [Troubleshooting](#8-troubleshooting)
9. [Permissions](#9-permissions)
10. [Known limitations](#10-known-limitations)
11. [Roadmap: making acapilot outstanding](#11-roadmap-making-acapilot-outstanding)

---

## 1. Why this exists

With AKS you have `kubectl`, k9s and Lens. Azure Container Apps (ACA) runs on Kubernetes too, but it hides the cluster, so none of those tools work. The only built-in view is the Azure portal, and it has real gaps for day-to-day work:

| Pain in the portal | Impact for us |
|---|---|
| The environment's app list has **no status column** | You open each app one by one to see whether it's running |
| 5 environments (`dev`, `qa`, `stg`, `uat`, `prd`) with ~19 apps each | ~95 apps to check by hand |
| A failed new revision is easy to miss | The old revision keeps serving, so a broken deployment looks "fine" |
| Logs are several clicks deep, one replica at a time | Debugging is slow |
| The environment has no diagnostic settings (the portal banner says so) | Logs from crashed replicas are **not stored anywhere** |

ACA has the same building blocks as Kubernetes, just under different names:

| k9s / AKS | Azure Container Apps |
|---|---|
| Cluster | Subscription + Managed Environment |
| Namespace | Resource group / Environment |
| Deployment | Container App |
| ReplicaSet | Revision |
| **Pod** | **Replica** |
| Container | Container |
| CronJob / Job | Container Apps Job → Executions |

acapilot puts those resources back into a keyboard-driven terminal view.

---

## 2. What's in the box

| Path | What it is | Use it when |
|---|---|---|
| `src/acapilot/` | The installable package: `acapilot` command (Python + [Textual](https://textual.textualize.io/)) | Daily use: browse, triage, logs, shell |
| `scripts/aca-status.sh` | One-shot status table (bash + `az` + `jq`) | CI checks, quick snapshots, scripting, `watch` mode |
| `tests/` | Unit and UI tests, run against mock Azure data | Before every commit; they run in CI |
| `tools/rename.py` | Rebrands the whole project in one command | If you pick a different name |
| `.github/workflows/ci.yml` | Lint + tests on GitHub Actions | — |

```
acapilot/
├── pyproject.toml          # packaging, dependencies, ruff + pytest config
├── src/acapilot/
│   ├── cli.py              # flags, config merge, debug log, start-up
│   ├── config.py           # ~/.acapilot/config.toml
│   ├── debug.py            # optional debug log of every Azure call
│   ├── azure.py            # ARM, Resource Graph, log stream, az CLI fallback
│   ├── mock.py             # fake Azure for --mock and tests
│   ├── models.py           # AppInfo + the status engine
│   ├── logs.py             # log level detection and colouring
│   ├── terminal.py         # new terminal tabs, OS clipboard
│   ├── branding.py         # name, colours, logo  (rename lives here)
│   └── ui/                 # chrome, apps, detail, describe, logs, modals, app
└── tests/                  # status, logs, config, azure retries, UI smoke tests
```

---

## 3. Quick start

### Use acapilot in five steps

1. **Install Azure CLI** and confirm that `az --version` works.
2. **Install acapilot** with `pipx`, or install the Windows executable from the
   [latest release](https://github.com/andetejas/acapilot/releases/latest).
3. **Sign in** with `acapilot --login` or `az login`.
4. **Start the app** with `acapilot`.
5. **Choose your scope**: press `g` to select a subscription and resource group,
   then use `e` or `1`–`9` to filter environments.

The app uses the Azure CLI session already stored by `az`; it does not save your
password, tenant secret, or access token. If a cached session is found, the TUI
shows the signed-in user. Press `L` to sign in again or `K` to log out and close
the app.

### Run locally from a clone

This is the normal developer workflow when you are working on acapilot itself:

```powershell
# Windows PowerShell
git clone https://github.com/andetejas/acapilot.git
cd acapilot
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m acapilot --mock       # safe offline UI demo
python -m pytest -q             # run the test suite
acapilot --login                # sign in through Azure CLI
acapilot                       # start the real Azure TUI
```

On macOS, Linux, WSL, or Git Bash, replace the environment setup with:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m acapilot --mock
```

The local editable install means Python uses your checked-out source immediately;
you do not need to rebuild the Windows executable while developing. Press `?`
inside the TUI for the complete key reference. On the apps screen, `g` selects
the Azure subscription and resource group, `L` starts login, and `K` logs out.

### Install

```bash
# one command for the whole team; needs Python 3.10+
pipx install git+https://github.com/andetejas/acapilot.git

# or from a clone
git clone https://github.com/andetejas/acapilot.git && cd acapilot
pipx install .                 # or: pip install -e ".[dev]" for development

az login
```

acapilot does not store Azure credentials. It uses the Azure CLI session from
`az login`. To manage that session through the command, use:

```powershell
acapilot --login     # opens Azure's normal interactive login flow, then exits
acapilot             # starts the TUI using that session
acapilot --logout    # signs the Azure CLI session out, then exits
```

Login is intentionally not forced on every startup, and logout is not automatic
when the TUI closes, because both actions affect the shared Azure CLI session and
could interrupt other Azure tools running under the same account.

For a team of developers, **pipx is the simplest distribution today**: it installs
the isolated Python application, keeps the `acapilot` command on `PATH`, and updates
cleanly with `pipx upgrade acapilot`. Chocolatey is a good later option for managed
Windows rollout, but it should publish the signed PyInstaller executable from the
release pipeline rather than ask developers to install Python dependencies.

No install needed to try it: `python -m acapilot --mock` from a clone works too.

### Install the current Windows release

Version tags publish a self-contained Windows executable and NuGet package to the
GitHub Release. NuGet is useful for internal artifact distribution; it does not
automatically add the command to `PATH` like Chocolatey does.

Download `acapilot.exe` from the [latest GitHub Release](https://github.com/andetejas/acapilot/releases/latest),
put it in a directory on `PATH`, and run it from **Windows Terminal**:

```powershell
acapilot --login
acapilot
```

To install the NuGet artifact instead, download the versioned `.nupkg` asset
from the release and unpack it:

```powershell
nuget install .\acapilot.0.9.6.nupkg -OutputDirectory .
& .\acapilot.0.9.6\tools\acapilot.exe --version
```

The executable may show a Windows SmartScreen “Unknown publisher” warning until
it is signed with an organization certificate. Verify that it came from this
repository's release before choosing **More info → Run anyway**.

### SmartScreen warning

Windows SmartScreen may show “Unknown publisher” for the GitHub Release executable
until it has a trusted Authenticode signature and reputation. This is not fixed by
changing Python code. For production distribution, sign `acapilot.exe` with an
organization certificate or Azure Trusted Signing before publishing it. Until then,
verify the SHA-256 checksum shown on the GitHub Release and use **More info → Run
anyway** only when the file came from the expected repository release.

### Run

```bash
acapilot --mock            # fake data, no Azure needed
acapilot                   # all environments you can access
acapilot -e dev            # start filtered to rfc-compass-cae-dev
acapilot -e prd --refresh 60
acapilot --write-config    # create ~/.acapilot/config.toml, then edit it
acapilot --debug           # also write ~/.acapilot/debug.log
```

| Flag | Default | Meaning |
|---|---|---|
| `-e, --env TEXT` | all | Start filtered to environments whose name contains `TEXT` |
| `-s, --subscription ID_OR_NAME` | all | Limit to subscriptions (repeatable) |
| `--refresh SECONDS` | `30` | Auto-refresh interval (minimum 10) |
| `--parallel N` | `8` | Parallel API calls when checking revisions |
| `--shell CMD` | `sh` | Command used when opening a shell in a container |
| `--exec auto\|window\|inline` | `auto` | Where `x` opens the shell: new terminal tab (falling back to this terminal), new tab only, or always in this terminal |
| `--logs auto\|rest\|az` | `auto` | Log source: REST first then az CLI, REST only, or az CLI only |
| `--mock` | off | Fake data for demos and development |
| `--read-only` | off | Block restarts, shells and secret values everywhere for this session |
| `--config PATH` | `~/.acapilot/config.toml` | Use a different config file |
| `--write-config` | — | Write a starter config file and exit |
| `--debug [PATH]` | off | Log every Azure call with status, timing and `x-ms-request-id` |
| `--version` | — | Print the version |

> **Windows:** run it inside **Windows Terminal** (a Git Bash, PowerShell or cmd tab). The old standalone Git Bash window (mintty) doesn't handle full-screen terminal apps well; if you must use it, run `winpty acapilot`.

### Configuration

`acapilot --write-config` creates `~/.acapilot/config.toml`. Flags always beat the file.

```toml
env = "dev"                       # start here
refresh = 30                      # seconds (minimum 10)
parallel = 8                      # simultaneous Azure calls
shell = "sh"                      # used by the shell action
exec = "auto"                     # auto | window | inline
logs = "auto"                     # auto | rest | az
subscriptions = ["RFC-COMMON-NPRD-02"]
read_only = ["*prd*", "*prod*"]   # environments where writes are blocked
show_secrets = true               # false disables revealing secret values entirely

[theme]
label = "#f0a45d"
border = "#2f81f7"
```

### Safety in production

Environments matching `read_only` (by default anything with `prd`, `prod` or `production` in the name)
refuse the actions that change or expose things: **restarting a revision**, **opening a shell**, and
**showing secret values**. acapilot says which config setting to change if you really mean it.
`--read-only` applies that to every environment for the session, which is a good default for a
shared or recorded screen.

### Debug log

`acapilot --debug` writes `~/.acapilot/debug.log`: one line per Azure call with method, URL, status code,
duration and the `x-ms-request-id`. That request id is what Azure support asks for, and the timings
show immediately whether you are being throttled.

### aca-status.sh (one-shot)

```bash
chmod +x scripts/aca-status.sh
./scripts/aca-status.sh               # every app, every environment
./scripts/aca-status.sh -e dev        # one environment
./scripts/aca-status.sh -e prd -w 30  # refresh every 30 seconds
```

Needs `az` (logged in) and `jq`. Works in Linux, macOS, WSL and Git Bash.

---

## 4. Using acapilot

### First run: step by step

1. **Install the prerequisites.** Use [Windows Terminal](https://aka.ms/terminal),
   install the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli),
   and make sure `az --version` works in PowerShell.
2. **Install acapilot.** For Python-based development, use
   `pipx install .` from a clone. For a Windows-only install, download
   `acapilot.exe` from the [latest GitHub Release](https://github.com/andetejas/acapilot/releases)
   and place it in a directory on your `PATH`.
3. **Sign in to Azure.** Run `acapilot --login`, or run `az login` directly.
   Select the tenant and subscriptions that contain your Container Apps.
   acapilot reuses this Azure CLI session and never stores your credentials.
   If a cached Azure CLI session is found, acapilot tells you who is signed in
   instead of silently pretending to perform a new login. Press `L` in the apps
   screen to open a fresh Azure login, or `K` to log out and close acapilot.
4. **Start the TUI.** Run `acapilot`. The first screen loads all accessible
   Container Apps. Use `acapilot -e dev` to start in a matching environment,
   or `acapilot -s <subscription-id>` to limit the subscription scope.
5. **Read the apps screen.** The header shows the current Azure context, signed-in
   user, environment, app counts, replica counts, problems, and refresh time.
   The table shows status, environment, app, replicas, image, active revision,
   and a diagnostic note.
6. **Choose the Azure context.** On the apps screen press `g` to choose a
   subscription and resource group. Choose **All subscriptions** or
   **All resource groups** to clear a scope. The header and frame title show
   the active scope, and the app table reloads immediately. Use `e` or `1`–`9`
   for environment filters inside that scope.
7. **Investigate a problem.** Select an app and press `Enter` for revisions and
   replicas. Press `a` to include inactive revisions, `d` to inspect configuration,
   and `l` to stream logs from a selected replica.
8. **Take an action carefully.** Use `x` for a shell in a new terminal tab,
   `X` for a shell in the current terminal, `o` for the Azure portal, or `u`
   for the app URL. Restarting a revision requires confirmation, and production
   environments are read-only by default.
9. **Get help or exit.** Press `?` for the in-app help screen, `/` to filter,
   `:` to run a command, `r` to refresh, and `q` to quit. Use
   `acapilot --logout` when you want to end the shared Azure CLI session.

For a no-risk trial, run `acapilot --mock`. It uses local sample data and does
not contact Azure or open real shells.

### Screens and navigation

```mermaid
stateDiagram-v2
    [*] --> Apps
    Apps --> AppDetail: Enter
    AppDetail --> Apps: Esc
    Apps --> Describe: d
    AppDetail --> Describe: d (selected revision)
    Describe --> Apps: Esc
    Describe --> AppDetail: Esc
    Describe --> RevealSecrets: s
    RevealSecrets --> Describe: y or n
    Apps --> Logs: l (first running replica)
    AppDetail --> Logs: l or Enter on a replica
    Logs --> AppDetail: Esc
    Logs --> Apps: Esc
    Apps --> ShellTab: x (new terminal tab, TUI keeps running)
    AppDetail --> ShellTab: x
    AppDetail --> ShellHere: X (this terminal)
    ShellHere --> AppDetail: exit + Enter
    AppDetail --> ConfirmRestart: R
    ConfirmRestart --> AppDetail: y or n
```

### Key bindings

**Apps list**

| Key | Action |
|---|---|
| `Enter` | Open app detail |
| `d` | Describe: overview, service/ingress, containers & images, env vars, secrets, scale, JSON |
| `l` | Live logs of the first running replica |
| `x` | Shell into the first running replica **in a new terminal tab** (acapilot keeps running) |
| `X` | Shell in this terminal instead |
| `/` | Filter by app, environment or status (`Esc` clears) |
| `e` | Cycle environment: dev → qa → uat → … → all |
| `g` | Choose the Azure subscription and resource group context |
| `p` | Show only problems (anything not `UP` or `IDLE`) |
| `L` | Run `az login` interactively and reload the context |
| `K` | Run `az logout` and close acapilot |
| `o` | Open the app in the Azure portal |
| `u` | Open the app's public URL |
| `r` | Refresh now |
| `:` | Command: type an environment name, `all`, `problems`, `help` or `quit` |
| `1`–`9` / `0` | Jump straight to the nth environment / show all (like k9s namespaces) |
| `?` | Help screen listing every key |
| `q` | Quit |

**App detail** (one row per revision → replica → container)

| Key | Action |
|---|---|
| `Enter` / `l` | Live logs for the selected replica/container |
| `d` | Describe, using the selected revision's containers, images and env vars |
| `x` / `X` | Shell into the selected container: new tab / this terminal |
| `R` | Restart the selected revision (asks for confirmation) |
| `a` | Toggle showing inactive revisions (useful for failed deployments) |
| `o` / `u` | Portal / URL |
| `r` | Refresh |
| `Esc` | Back |

**Describe** (like `kubectl describe` / k9s `d`)

| Key | Tab / action |
|---|---|
| `1` | **Overview**: status, workload profile, revision mode, managed identity, registries, Dapr, created / last modified **and by whom**, outbound IPs |
| `2` | **Service / ingress**: internal vs external, URL, in-environment address (`http://app-name`), ports, transport, CORS, IP restrictions, custom domains, traffic split |
| `3` | **Containers**: image (full registry path and tag), CPU, memory, command/args, probes, volume mounts; init containers included |
| `4` | **Env vars**: name, value, and source (plain value or `secret: name`) per container |
| `5` | **Secrets**: name, stored in app or Key Vault reference, identity, which env vars use it, value |
| `6` | **Scale**: min/max replicas, cooldown, polling, scale rules and their auth |
| `7` | **JSON**: full app resource, selectable (`Ctrl+C` copies a selection) |
| `s` | Show/hide secret values (asks first, warns in prod, hidden again when you leave the screen) |
| `y` | Copy the selected value: env var, secret (once shown), image, URL, or JSON |
| `r` / `Esc` | Refresh / back |

> ACA has no ConfigMaps. Configuration is env vars (plain or `secretRef`), secrets (stored in the app or Key Vault references), and volumes (Azure Files or secret volumes). All of it is shown in tabs 3–5.

**Logs**

| Key | Action |
|---|---|
| Mouse drag + `Ctrl+C` | Select any lines and copy them |
| `y` | Copy all visible lines (respects errors-only) |
| `s` | Save visible lines to `./acapilot-logs/<app>-<replica>-<time>.log` |
| `e` | Errors only on/off (nothing is lost while filtered) |
| `w` | Wrapped view for long lines (selection works in the default view) |
| `f` | Follow new lines on/off |
| `c` | Clear |
| `Esc` | Back (stops the stream) |

### Status meanings

| Status | Meaning | What to do |
|---|---|---|
| `UP` | Running, replicas > 0, healthy | Nothing |
| `IDLE` | Scaled to zero | Normal for scale-to-zero apps; check if unexpected |
| `DEPLOYING` | Provisioning, or a revision is activating | Wait, then refresh |
| `REV-FAIL` | **Newest revision never became ready**; the old one is still serving | Open the app, press `a`, check the failed revision's logs |
| `UNHEALTHY` | An active revision reports Unhealthy | Check probes and logs |
| `STOPPED` | App stopped, or no active revision | Start it, or activate a revision |
| `FAILED` | Provisioning or revision failed | Check the portal's activity log and system logs |
| `UNKNOWN` | Revisions couldn't be read | See the DETAIL column; usually permissions |

### Log colours

| Colour | When |
|---|---|
| Red (level word bold) | Level is error/fatal/critical/panic, .NET `fail:`/`crit:`, JSON `level ≥ 50`, exceptions, and **stack-trace lines that follow an error** |
| Yellow | Warnings |
| Normal | Everything else, including `INFO … 0 errors` (an explicit level always wins over words in the message) |

Recognised formats include plain `ERROR`/`WARN` tokens (Spring Boot, log4j), JSON (`level`, `severity`, `@l`, pino numeric levels), .NET console prefixes, logfmt `level=error`, Go `panic:`, Python tracebacks, and Node `TypeError: …`.

---

## 5. Architecture

### Component view

```mermaid
flowchart LR
    subgraph Local["Your machine"]
        User["You in Windows Terminal"]
        subgraph TUI["acapilot (Textual)"]
            Apps["AppsScreen<br/>all apps + status"]
            Detail["AppScreen<br/>revisions, replicas, containers"]
            Logs["LogScreen<br/>live logs, colouring, filters"]
            Client["AzureClient<br/>REST + token cache"]
        end
        AzCli["az CLI<br/>login, exec, log fallback"]
    end

    subgraph Azure["Azure"]
        ARG["Azure Resource Graph<br/>list apps across subscriptions"]
        ARM["ARM REST API<br/>Microsoft.App"]
        Stream["ACA log stream<br/>region.azurecontainerapps.dev"]
    end

    User --> Apps
    Apps --> Detail
    Detail --> Logs
    Apps --> Client
    Detail --> Client
    Logs --> Client
    Client -- "token from az login" --> AzCli
    Client --> ARG
    Client --> ARM
    Client --> Stream
    Detail -- "x: shell" --> AzCli
    Client -. "fallback when REST logs fail" .-> AzCli
    AzCli --> ARM
    AzCli --> Stream
```

### Loading and refreshing the app list

```mermaid
sequenceDiagram
    autonumber
    participant UI as AppsScreen
    participant C as AzureClient
    participant ARM as ARM API
    participant ARG as Resource Graph

    UI->>C: load() on start and every 30s
    C->>ARM: GET /subscriptions (first load only)
    C->>ARG: POST resources query (all container apps)
    ARG-->>C: id, env, image, provisioningState, latest and ready revision, fqdn
    C-->>UI: show rows immediately (status pending)
    par up to 8 at a time, only apps in the environment on screen
        C->>ARM: GET app/revisions (retries 429 / 5xx with backoff)
        ARM-->>C: active, replicas, healthState, runningState
        C-->>UI: update that row's status (redraws debounced)
    end
    UI->>UI: status bar counts + "updated HH:MM:SS"
```

The UI never waits for all ~95 apps: rows appear from one fast Resource Graph query, and each status fills in as its revision call returns. Previous statuses are kept during a refresh, so the screen doesn't flicker.

Two things keep this fast and safe against Azure throttling:

- **Only the environment on screen is checked.** With 5 environments that is about 19 revision calls per refresh instead of ~95. Apps in other environments show `…` until you switch to them with `1`-`9` or `e`. Press `0` to show and check everything.
- **Throttling is survived and shown.** 429 and 5xx responses are retried with backoff (honouring `Retry-After`), the header counts calls and throttled responses, and if a refresh takes longer than the interval, acapilot automatically slows the refresh down and tells you.

### How a status is decided

```mermaid
flowchart TD
    Start["Fetch app revisions"] --> Ok{"Call succeeded?"}
    Ok -- no --> UNKNOWN["UNKNOWN"]
    Ok -- yes --> F{"Provisioning Failed, or an active<br/>revision Failed or Degraded?"}
    F -- yes --> FAILED["FAILED"]
    F -- no --> S{"App Stopped, or<br/>no active revision?"}
    S -- yes --> STOPPED["STOPPED"]
    S -- no --> D{"Provisioning in progress, or<br/>revision Activating or Processing?"}
    D -- yes --> DEPLOYING["DEPLOYING"]
    D -- no --> R{"latestRevision differs from<br/>latestReadyRevision?"}
    R -- yes --> REVFAIL["REV-FAIL"]
    R -- no --> H{"Any active revision Unhealthy?"}
    H -- yes --> UNHEALTHY["UNHEALTHY"]
    H -- no --> Z{"Total replicas = 0?"}
    Z -- yes --> IDLE["IDLE"]
    Z -- no --> UP["UP"]
```

### Opening a log stream

```mermaid
flowchart TD
    Press["Press l or Enter on a replica"] --> Mode{"--logs mode"}
    Mode -- "auto or rest" --> Token["POST app/getAuthToken"]
    Token --> A["1. Replica's published logStreamEndpoint"]
    A -- "HTTP 200" --> Streaming["Stream lines into LogScreen"]
    A -- "error" --> B["2. URL built from the live app's eventStreamEndpoint"]
    B -- "HTTP 200" --> Streaming
    B -- "error, auto mode" --> C["3. az containerapp logs show --follow"]
    B -- "error, rest mode" --> Fail["Show errors in red + az command to try"]
    Mode -- "az" --> C
    C -- "process started" --> Streaming
    C -- "az missing or fails" --> Fail
    Streaming --> Style["LogStyler: level detection, red errors,<br/>stack traces, counters"]
    Style --> View["RichLog view: e errors only, f follow, c clear"]
```

Every attempt is printed in the log pane (red when it fails), and the first line after connecting says which source won, for example `connected via az CLI`.

---

## 6. How it works

### Azure APIs used

| Purpose | Call | API version |
|---|---|---|
| Subscriptions | `GET /subscriptions` | `2022-12-01` |
| List all apps | `POST /providers/Microsoft.ResourceGraph/resources` | `2022-10-01` |
| Revisions | `GET {appId}/revisions` | `2024-03-01` |
| Replicas | `GET {appId}/revisions/{rev}/replicas` | `2024-03-01` |
| Restart revision | `POST {appId}/revisions/{rev}/restart` | `2024-03-01` |
| Describe (config, ingress, template) | `GET {appId}` | `2024-03-01` |
| Secret values (on demand) | `POST {appId}/listSecrets` | `2024-03-01` |
| Log stream token | `POST {appId}/getAuthToken` | `2024-03-01` |
| Live logs | `GET https://{region}.azurecontainerapps.dev/…/replicas/{replica}/logstream` | — |
| Shell | `az containerapp exec` in a new terminal tab (`wt new-tab`), or in the current terminal with `X` | — |

The Resource Graph query that powers the list:

```kql
resources
| where type =~ 'microsoft.app/containerapps'
| extend envId = coalesce(tostring(properties.managedEnvironmentId), tostring(properties.environmentId))
| project id, name, subscriptionId, resourceGroup, location,
    env = tostring(split(envId, '/')[8]),
    prov = tostring(properties.provisioningState),
    running = tostring(properties.runningStatus),
    latest = tostring(properties.latestRevisionName),
    ready = tostring(properties.latestReadyRevisionName),
    fqdn = tostring(properties.configuration.ingress.fqdn),
    eventStream = tostring(properties.eventStreamEndpoint),
    image = tostring(properties.template.containers[0].image),
    containerCount = array_length(properties.template.containers)
```

You can paste this into **Resource Graph Explorer** in the portal and pin it to a dashboard for a no-install status view (without replica counts).

### Authentication

There's no separate login: `AzureCliCredential` reuses your `az login` session, and tokens are cached and refreshed 5 minutes before they expire. Anything you can see with `az`, acapilot can see.

### Code map (`src/acapilot/`)

| Section | Responsibility |
|---|---|
| `AppInfo` | Data model + status decision logic |
| `AzureClient` | ARM, Resource Graph, log stream (with 3-step fallback), az CLI subprocess |
| `MockAzure` | Fake subscriptions, apps, replicas and mixed-format logs for `--mock` |
| `LogStyler` | Log level detection and colouring, stack-trace continuation |
| `AppsScreen` | Main table, filters, auto-refresh, status bar |
| `AppScreen` | Revision/replica/container table with images, restart, inactive revisions |
| `DescribeScreen` | Tabs for overview, service/ingress, containers, env vars, secrets (reveal on demand), scale, JSON |
| `K9sScreen` / `Crumbs` | Shared k9s-style chrome: info block, key hints, logo, framed table, breadcrumbs |
| `HelpScreen` | `?` help with all keys, grouped by screen |
| `LevelHighlighter` | Keeps log colours inside the selectable `Log` widget |
| `LogScreen` | Streaming worker, selectable log view + wrapped view, copy/save, counters, errors-only |
| `open_in_new_terminal` / `native_copy` | Shell in a new Windows Terminal tab (or tmux/Terminal.app window); OS clipboard |
| `ConfirmScreen` | y/n modal for risky actions |
| `Acapilot` | App shell: portal/URL opening, picking a replica, exec hand-over |

---

## 7. What we built, step by step

| Step | What | Why |
|---|---|---|
| 1. Design | Mapped k9s concepts to ACA; chose Resource Graph + ARM + log stream as data sources | ACA has pods (replicas), they're just hidden |
| 2. `aca-status.sh` | One-command status for every app, parallel revision checks, colour table, watch mode | Stop clicking through the portal immediately |
| 3. Git Bash fix | Stopped passing `/subscriptions/...` IDs to `jq.exe` as arguments; strip `\r` from Windows `jq` output; print the first real API error | Git Bash rewrote the IDs as Windows paths, so every app showed `UNKNOWN` |
| 4. `src/acapilot/ui/` TUI | Three screens, filters, env cycling, problems-only, auto-refresh, exec, restart with confirmation, portal/URL shortcuts, mock mode | Interactive, k9s-like workflow |
| 5. Focus bug | Hidden filter box stole keyboard focus at startup | Keys were being typed into the invisible filter |
| 6. Log stream fallback | Replica endpoint → app event stream → az CLI, each attempt shown, clean process shutdown | Real environment returned `HTTP 500` from the log stream |
| 7. Log colouring | Level-aware red/yellow, stack traces, error/warning counters, `e` errors-only | Errors must stand out; `INFO … 0 errors` must not |
| 8. Shell in a new tab | `x` opens `az containerapp exec` in a new Windows Terminal tab; `X` runs it here, with leftover keystrokes flushed and a pause before returning | Running the shell inside the TUI's terminal sometimes disconnected immediately, and you lost the TUI while in the shell |
| 9. Copyable logs | Switched to Textual's selectable `Log` widget while keeping colours; `y` copy all, `s` save to file; removed the `Ctrl+C` = quit override | The previous log widget couldn't select text at all |
| 10. Images | IMAGE column in the app list and per container in app detail | See which build is running where |
| 11. Describe screen | Overview, service/ingress, containers, env vars, secrets (reveal on demand), scale rules, JSON | Service details, configuration and secrets were missing |
| 12. k9s-style skin | Header with info block, key hints and ASCII logo; framed `resource(scope)[count]` titles; breadcrumbs; green cursor; k9s palette; `:` commands; `1`-`9` environment jumps; `?` help | The UI should feel familiar to anyone who has used k9s |

Everything was tested headlessly against mock data, including a simulation of the `HTTP 500` log case and 25 log formats. The real Azure calls have only been exercised in the `rfc-compass` subscription.

---

## 8. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `aca-status.sh` shows every app as `UNKNOWN` in Git Bash | Old script version: Git Bash path rewriting and CRLF from `jq.exe` | Use the current script; it prints the real error at the bottom if calls still fail |
| `Could not open log stream: 500` | Log stream endpoint rejected the request | Use `--logs auto` (default) so it falls back to az CLI; confirm with `az containerapp logs show -n APP -g RG --revision REV --replica REPLICA --container NAME --tail 20` |
| Logs connect "via az CLI" | Direct REST stream refused, CLI works | Fine to keep using; share the red `failed:` lines to fix REST |
| `prd` / `stg` environments missing | Different subscription you can't see yet (dev is in `RFC-COMMON-NPRD-02`) | `az account list -o table`; request access or activate your PIM role, then refresh |
| "has no running replicas (scaled to zero?)" | App is `IDLE` | Send a request to wake it, or check Log Analytics history |
| Shell connects then immediately says `Disconnecting...` | Old version: ran the shell inside the TUI's own terminal session | Update; `x` now opens a new tab. If you use `X`, wait a moment before typing |
| `x` opens the shell here instead of a new tab | `wt.exe` not found (not running Windows Terminal) | Install Windows Terminal, or use `--exec inline` deliberately |
| App detail is empty after pressing Enter | Old version showed nothing while the call was slow or failing | Update: the table now always shows `loading…` and then the rows or a red error line explaining why |
| `a` (all revisions) seems to do nothing | Same cause: the reload was silently stuck | Update; the table shows `loading all revisions…` and the frame subtitle says active vs all |
| Everything is slow or freezes for seconds | ~95+ apps across 4 subscriptions meant ~95 revision calls per refresh, and a redraw per result | Update: only the visible environment is checked, redraws are debounced, calls retry with backoff and the refresh interval adapts. Stay filtered to one environment (`1`-`9`) |
| Header shows `Azure API … 12 throttled` | ARM is rate-limiting you | Filter to one environment, raise `--refresh`, or lower `--parallel` |
| Context shows `4 subscriptions` | You can see apps from several subscriptions | It now shows the subscription of the app under the cursor; the summary only appears when nothing is selected |
| `p` seems to show everything | Apps whose revisions could not be read count as `UNKNOWN`, which is a problem state | The header now shows how many are unreadable, and the status bar shows a `problems only` badge when the filter is on |
| Can't select log text | Wrapped view (`w`) is on, or an old version | Press `w` to return to the default view, then drag with the mouse; in Windows Terminal, Shift+drag also selects |
| Copy works but nothing is in the clipboard | Terminal blocks OSC 52 and no OS clipboard tool was found | Windows uses `clip.exe`; on Linux install `xclip` or `wl-copy`; or use `s` to save to a file |
| Secret values show `(not returned)` or an error | Key Vault reference not resolvable, or missing `listSecrets` permission | Check the identity has Key Vault access; see Permissions |
| Shell doesn't open, command copied to clipboard | Terminal can't hand over control | Run in Windows Terminal, or paste the copied command |
| Shell fails immediately | Image has no `sh` (distroless) | Try `--shell bash`; distroless images have no shell at all |
| Garbled or frozen screen on Windows | Running in mintty | Use Windows Terminal, or `winpty acapilot` |
| Logs vanish after a crash | No diagnostic settings on the environment | Environment → Monitoring → Diagnostic settings → send `ContainerAppConsoleLogs` and `ContainerAppSystemLogs` to Log Analytics (all 5 environments) |

---

## 8a. Development

```bash
pip install -e ".[dev]"
pytest                 # 60 tests: status engine, log colouring, config, Azure retries, UI smoke tests
ruff check src tests   # lint
pytest --cov=acapilot     # coverage (currently ~72%)
```

The UI tests drive the real screens against `MockAzure` with Textual's `run_test` pilot, so a broken
key binding or a blank table fails the build. CI runs lint and tests on Python 3.10–3.13, on Linux and
Windows (`.github/workflows/ci.yml`).

To rename the project (see the name discussion below), run `python tools/rename.py <newname>`: it
renames the package, the command, the class and every mention in code, docs and CI.

## 9. Permissions

| Feature | Needs |
|---|---|
| List apps, revisions, replicas | Reader on the subscriptions or resource groups |
| Live logs and shell | `Microsoft.App/containerApps/getAuthToken/action` (included in Contributor) |
| Restart revision | `Microsoft.App/containerApps/revisions/restart/action` (included in Contributor) |
| Show secret values | `Microsoft.App/containerApps/listSecrets/action` (included in Contributor) |
| Describe (everything except secret values) | Reader |

A good setup: Reader in `prd` for everyone, Contributor (or a custom role with the two actions above) only where people should be able to act.

---

## 10. Known limitations

- **Polling, not events.** Status refreshes every 30 s (configurable); there's no push notification from Azure.
- **Only the environment on screen is status-checked.** Other environments show `…` until you switch to them (`1`-`9`, `e`, or `0` for all). This is deliberate: it keeps ARM calls roughly 5× lower.
- **Live logs only.** Replicas that already crashed or scaled to zero have no live stream; history needs Log Analytics (see roadmap).
- **Shell depends on the az CLI**, and on a shell existing in the image. New-tab mode needs Windows Terminal (`wt`), tmux, or Terminal.app; otherwise it runs in the current terminal.
- **Log selection is per view.** The default view supports mouse selection but doesn't wrap long lines (scroll sideways); the wrapped view (`w`) doesn't support selection.
- **Secret values are fetched on demand** and never cached or written to disk; Key Vault references may not return a value.
- **Console logs only**, no system logs (image pulls, probes, OOM) yet.
- **Single file.** About 1,200 lines; fine for now, but it needs splitting before it grows much further.
- **Restart is per revision.** ACA doesn't support restarting a single replica.

---

## 11. Roadmap: making acapilot outstanding

The goal: acapilot becomes the first thing anyone on the team opens when something is wrong in any environment, faster than the portal for **seeing**, **diagnosing** and **acting**.

### Target architecture

```mermaid
flowchart LR
    subgraph UI["acapilot UI layer"]
        Views["Views: apps, detail, logs, events,<br/>metrics, jobs, compare, timeline"]
        Palette["Command palette + keymap config"]
    end

    subgraph Core["Core services"]
        Store["State store + cache<br/>(TTL, diffing, offline snapshot)"]
        Status["Status engine + alert rules"]
        Plugins["Plugin hooks<br/>(custom actions, pipelines)"]
        Safety["Safety layer<br/>(read-only prod, typed confirms, audit log)"]
    end

    subgraph Providers["Azure providers"]
        P1["Resource Graph + change history"]
        P2["ARM Microsoft.App"]
        P3["Log stream + exec websocket"]
        P4["Log Analytics (KQL)"]
        P5["Azure Monitor metrics"]
        P6["Azure DevOps / GitHub deployments"]
    end

    Views --> Store
    Palette --> Views
    Store --> Status
    Views --> Safety
    Safety --> Plugins
    Store --> P1
    Store --> P2
    Views --> P3
    Store --> P4
    Store --> P5
    Plugins --> P6
```

### Phase 1: Harden the foundation

Make it reliable and easy for the whole team to install.

| Item | Status |
|---|---|
| Package structure | ✅ `src/acapilot/` with `azure`, `models`, `logs`, `ui/…`; `pyproject.toml`; `pipx install .`; `acapilot` command |
| Tests + CI | ✅ 60 tests (status engine, log colouring, config, Azure retries, UI pilot tests); GitHub Actions + Azure Pipelines, Linux and Windows, Python 3.10–3.13 |
| Config file | ✅ `~/.acapilot/config.toml` with `--write-config`, including theme overrides |
| Production safety | ✅ Read-only environments (prod by default) block restart, shell and secret values; `--read-only` for a whole session. Next: type-the-app-name confirmation and a local audit log |
| Resilience | ✅ Retry/backoff on 429 and 5xx, short timeouts, call and throttle counters, adaptive refresh. Next: cache statuses on disk between runs and show stale-data age per row |
| Debug mode | ✅ `--debug` logs every call with status, timing and `x-ms-request-id` |
| Validate REST logs | Confirm the direct log stream against real environments; once it's stable, keep az CLI only as a fallback |
| Context switching | Named contexts (tenant + subscriptions + env filter) like `kubectl` contexts: `acapilot --context nprd` |
| Keymap in config | Let the config file rebind keys, like a k9s `hotkeys.yaml` |

### Phase 2: Deep observability

Diagnose without leaving the terminal.

| Item | Detail |
|---|---|
| Historical logs | Log Analytics (KQL) view with time range picker (15m / 1h / 24h / custom); works for crashed and scaled-to-zero replicas |
| System logs | Environment event stream: image pull failures, probe failures, OOMKilled, scaling events |
| Events view | Per-app timeline of restarts, crash loops, revision changes, with reasons |
| Log search | `/` inside logs with highlight, `n`/`N` to jump, regex support, save filter presets |
| Multi-replica tail | Merge logs of all replicas of an app (like `stern`), each replica with its own colour prefix |
| Export | ✅ Done (`y` copy, `s` save, mouse selection). Next: export a time range from Log Analytics |
| Metrics header | CPU, memory, requests, restarts and replica count as sparklines from Azure Monitor |
| Revision details | ✅ Done in the describe screen. Next: diff two revisions (image, env, probes, scale) to see what changed in a deployment |
| Crash-loop detector | Flag apps whose restart count grows between refreshes, with a new `CRASHLOOP` status |

### Phase 3: Operate from the terminal

Fix problems where you find them.

| Item | Detail |
|---|---|
| Traffic management | Split traffic between revisions, activate/deactivate revisions, roll back to the previous revision in one key |
| Scaling | Edit min/max replicas; wake a scaled-to-zero app |
| Container Apps Jobs | List jobs and executions, start a job, stream execution logs, show failed executions |
| Native exec | WebSocket exec built into acapilot (no az CLI dependency), with resize support, optionally as a split pane inside the TUI |
| Dapr and components | View Dapr components, bindings and which apps use them |
| Secrets and config | ✅ View done (describe tabs 3–5). Next: edit env vars, rotate secrets, flag unused secrets and failing Key Vault references |
| Bulk actions | Multi-select apps (`space`) and restart or open logs for several at once |

### Phase 4: Outstanding features

The features that would set acapilot apart from the portal, az-tui and generic dashboards.

| Item | Why it's valuable |
|---|---|
| **Environment compare / drift view** | Side-by-side dev → qa → stg → uat → prd: image tags, revision, replicas, config differences. Instantly answers "what's deployed where?" and "why does it work in qa but not prd?" |
| **Deployment timeline** | Resource Graph change history + pipeline runs: who changed what, when, and which commit. Jump from a `REV-FAIL` to the change that caused it |
| **Alerts and notifications** | Desktop notification / terminal bell when an app turns `FAILED`, `REV-FAIL` or starts crash-looping; optional Teams webhook |
| **AI error assistant (opt-in)** | Select an error burst or stack trace and get a plain-language explanation and likely cause via an LLM API; secrets and PII scrubbed before sending |
| **Standup / incident report** | One key exports a Markdown or HTML snapshot of all environments' status and recent errors |
| **Health score per environment** | A single number per environment combining status, restarts and error rate, shown in the header |
| **Plugin actions** | Team-defined shortcuts, for example "redeploy via Azure DevOps pipeline", "open Grafana dashboard", "create incident ticket" |
| **Team web mode** | Serve the same UI in a browser (`textual serve`) as a shared read-only dashboard |
| **Skins and accessibility** | Skin files like k9s (`~/.acapilot/skin.yaml`), colour-blind-friendly palette, light theme, configurable status symbols (not colour alone) |
| **Easy distribution** | Single executable (PyInstaller) via `winget`/`scoop`; later consider a Go rewrite (Bubble Tea or tview) for instant startup |

### Prioritisation

| Priority | Items | Effort | Impact |
|---|---|---|---|
| **Now** | Diagnostic settings on all 5 environments, package + CI, production read-only mode, validate REST logs | Low | High |
| **Next** | Log Analytics history, system logs, events view, multi-replica tail, log search | Medium | High |
| **Then** | Environment compare view, deployment timeline, crash-loop detector, alerts | Medium | Very high |
| **Later** | Traffic/rollback, jobs, native exec, plugins, AI assistant, web mode, single binary | Medium–High | High |

### Suggested milestones

| Version | Scope |
|---|---|
| `v0.5` | Status list, detail, live logs with fallback, colours, exec, restart, mock mode |
| `v0.6` | Shell in new tab, selectable/copyable logs + save, image columns, describe screen (service, containers, env vars, secrets, scale, JSON) |
| `v0.7` | k9s-style skin: header info + hints + logo, framed titles, breadcrumbs, `:` commands, environment number keys, `?` help |
| `v0.7.1` | Scale fixes: per-environment status loading, retry/backoff on throttling, debounced redraws, adaptive refresh, never-blank detail screen, per-app context, API call counters |
| `v0.6.x` | Package + tests + CI, config file, prod read-only mode, debug log |
| `v0.7` | Log Analytics history + system logs + log search + export |
| `v0.8` (current) | **Phase 1 done**: installable package, config file, read-only environments, debug log, tests + CI, rename tool |
| `v0.9` | Events and crash-loop detection, metrics sparklines, multi-replica tail |
| `v0.10` | Environment compare view + deployment timeline + alerts |
| `v1.0` | Traffic/rollback, jobs, native exec, plugin actions, packaged binary for the whole team |

---

### Related tools

- [az-tui](https://github.com/IAL32/az-tui): an open-source Go TUI for ACA that wraps the az CLI. Useful for comparing ideas.
- The **Aspire Dashboard** link in the environment's portal page: per-app logs, traces and metrics when apps emit OpenTelemetry. It complements acapilot rather than replacing it.
