<p align="center">
  <img src="assets/acapilot.svg" width="72" alt="acapilot cloud and container mark">
</p>

<h1 align="center"><code>acapilot</code></h1>

<p align="center">
  <strong>A keyboard-driven terminal cockpit for Azure Container Apps.</strong><br>
  Find problems, inspect revisions, compare environments and follow logs without hopping through the portal.
</p>

<p align="center"><code>AZURE CONTAINER APPS · TERMINAL CONTROL DECK</code></p>

<p align="center">
  <a href="https://github.com/andetejas/acapilot/actions/workflows/ci.yml"><img src="https://github.com/andetejas/acapilot/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/andetejas/acapilot/actions/workflows/release.yml"><img src="https://github.com/andetejas/acapilot/actions/workflows/release.yml/badge.svg" alt="Release workflow"></a>
  <a href="https://github.com/andetejas/acapilot/releases/latest"><img src="https://img.shields.io/github/v/release/andetejas/acapilot" alt="Latest release"></a>
  <a href="https://github.com/andetejas/acapilot/actions/workflows/codeql.yml"><img src="https://github.com/andetejas/acapilot/actions/workflows/codeql.yml/badge.svg" alt="CodeQL"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/andetejas/acapilot"><img src="https://api.scorecard.dev/projects/github.com/andetejas/acapilot/badge" alt="OpenSSF Scorecard"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
</p>

> acapilot is an independent open-source project. It is not made, endorsed or supported by Microsoft; "Azure" is a
> trademark of Microsoft Corporation.

If you know [k9s](https://k9scli.io) for Kubernetes, acapilot brings the same keyboard-first idea to Azure Container
Apps. It is written in Python and uses [Textual](https://textual.textualize.io) and [Rich](https://rich.readthedocs.io)
for its terminal UI.

## Try it in 30 seconds

No Azure account or network access is needed to explore the interface:

```console
acapilot --mock
```

The mock mode uses offline sample data. Press `?` for the key map, `w` to inspect a failing app, `l` to open logs,
and `q` to quit. To use your own Azure Container Apps, follow [Install](#install), sign in, and start acapilot.

<p align="center">
  <a href="#a-quick-tour">Tour</a> ·
  <a href="#install">Install</a> ·
  <a href="#use-the-app">Use</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#permissions-and-safety">Safety</a> ·
  <a href="#updating">Updates</a> ·
  <a href="#troubleshooting">Troubleshooting</a> ·
  <a href="#development-and-releases">Contributing</a>
</p>

## A quick tour

Each animation is a recording of the running Textual UI with offline mock data. The adjacent still image is available
for readers who prefer not to view motion; the GIFs contain no real Azure resources, account identifiers, or secrets.

### Find the cause, not just the status

Select an app with a failed revision and press `w` to see evidence, confidence, and suggested next steps.

<picture>
  <source srcset="assets/demos/triage.png" media="(prefers-reduced-motion: reduce)">
  <img src="assets/demos/triage.gif" alt="The acapilot app list opens a diagnosis showing a failed revision, port mismatch evidence, confidence, and next steps">
</picture>

[Open the still image](assets/demos/triage.png)

### Follow and filter logs

Press `l` to follow app and system events, then `e` to focus on errors.

<picture>
  <source srcset="assets/demos/logs.png" media="(prefers-reduced-motion: reduce)">
  <img src="assets/demos/logs.gif" alt="The acapilot app list opens a live log view, then filters it to error lines">
</picture>

[Open the still image](assets/demos/logs.png)

### Compare environments

Press `c` on an app to compare its configuration across environments; differences are highlighted and secret values
stay masked.

<picture>
  <source srcset="assets/demos/compare.png" media="(prefers-reduced-motion: reduce)">
  <img src="assets/demos/compare.gif" alt="The acapilot app list selects a matching app in another environment and shows configuration differences">
</picture>

[Open the still image](assets/demos/compare.png)

To update a demo, run `acapilot --mock`, record the interaction described above, and replace its GIF and matching final
still in `assets/demos/`. These demos are separate from the static SVG regression snapshots; see
[Development and releases](#development-and-releases) for the snapshot update command.

## What it does

| Screen or action | What you can see or do |
|---|---|
| **Apps** | Inventory across selected subscriptions, with status, image, replicas, region, deployment time and a preview. Search, filter, sort or show problem apps only. |
| **Why?** (`w`) | Diagnosis from revisions, replicas, Azure events and recent container output, with evidence, confidence and next steps. |
| **Compare** (`c`) | Side-by-side image, revision, resource, scaling, environment-variable, probe, ingress and identity differences. Secret values are never read for comparison. |
| **What changed?** (`D`) | Two revisions of one app side by side: image, resources, scale, environment variables and probes. Defaults to the newest revision against the last healthy one. |
| **Logs** (`l`) | App output and Azure system events in one stream. Filter, pause, mark, copy or save lines. |
| **Describe** (`d`) | App and revision configuration in tabs, with secret values masked. |
| **Details** (`Enter`) | Revisions, traffic, replicas and containers; restart a revision after confirmation. |
| **Metrics** (`m`) | CPU, memory, requests, latency, replicas and restarts, plus recent activity-log changes. |
| **Shell** (`x`) | Run `az containerapp exec` in a new terminal tab or the current terminal. |

Browsing is read-only. Actions require confirmation, and production-like environments are read-only by default.
Azure RBAC remains the source of truth for access.

## Install

### Windows (recommended)

Download and extract the zip from [latest release](https://github.com/andetejas/acapilot/releases/latest). It contains
the Chocolatey package, `install.ps1`, and `INSTALL.txt`. Run:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

When prompted for the package folder, press Enter to use `C:\packages\acapilot` or choose a shared folder; approve the
administrator (UAC) prompt. The installer registers the package folder as the `acapilot-local` Chocolatey source,
installs `acapilot.exe` under `C:\ProgramData\acapilot` on `PATH`, and saves the update source in
`~\.acapilot\config.toml` for the `U` upgrade command.

The package and install folders are locked so only administrators can change them while other users can still run the
tool. This helps prevent package or DLL planting on shared machines. See
[SECURITY.md](SECURITY.md#install-folders-shared-machines); `-KeepFolderPermissions` leaves an existing folder's
permissions unchanged.

**Portable per-user install (no admin):** run `install.ps1 -Portable` from the extracted release zip. It copies the
executable to `%LOCALAPPDATA%\Programs\acapilot` and adds that folder to your user `PATH`. Without Chocolatey, a
non-admin run also offers this option. To upgrade, run `install.ps1 -Portable` from the next release zip; if Windows
says the executable is in use, close acapilot and retry. A failed replacement leaves the existing copy intact.

**Verify a release:** every zip has a `.sha256` checksum, signed GitHub build provenance, and an SBOM. Compare the
download with the checksum file and verify the attestation:

```powershell
Get-FileHash .\acapilot-X.Y.Z-windows.zip
gh attestation verify .\acapilot-X.Y.Z-windows.zip -R andetejas/acapilot
```

Until Authenticode signing is available, Windows SmartScreen may show an "Unknown publisher" warning.

Uninstall with `choco uninstall acapilot -y`; your Azure CLI login and config are kept.

### Windows without administrator rights

1. Install the Azure CLI for your user: download its [ZIP package](https://aka.ms/installazurecliwindowszipx64), extract
   it (for example under `%LOCALAPPDATA%\Programs\azure-cli`), add its `bin` folder to your user `PATH`, then check
   `az --version` in a new terminal.
2. Run `install.ps1 -Portable` from the acapilot release zip.
3. In a new terminal, run `acapilot doctor`, `acapilot --login`, then `acapilot`.

If script execution is blocked, rename the `.nupkg` to `.zip`, extract it, copy `tools\acapilot.exe` into
`%LOCALAPPDATA%\Programs\acapilot`, and add that folder to your user `PATH`. If AppLocker or Defender Application
Control blocks executables in your profile, ask IT to allow the program or use the Python install where permitted.

### macOS, Linux or WSL

Python 3.10 or later is required:

```bash
python3 -m pip install "git+https://github.com/andetejas/acapilot.git"
acapilot
```

### Shared team folder

For a small team without a package server, a release owner can copy each release to a shared folder, for example
`\\fileserver\tools\acapilot`. Each teammate runs the installer once with that folder as the package source. After
that, teammates see the update badge when a new package appears and press `U` to upgrade. Unattended install:

```powershell
.\install.ps1 -PackageDir \\fileserver\tools\acapilot -Yes
```

The release is also available on GitHub Packages; see [Updating](#updating) for feed setup.

## Sign in and start

acapilot reuses your Azure CLI login; it stores no passwords or tokens. Install the
[Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli), then:

```powershell
az --version          # check the Azure CLI is installed
acapilot doctor       # check that everything acapilot needs is in place
acapilot audit --since 7d  # review recent local action metadata
acapilot --login      # sign in (runs az login), then exit
acapilot              # start
acapilot --mock       # try it with offline sample data, no Azure needed
```

`acapilot --login` runs `az login` and exits. `L` signs in again from the UI; `K` signs out. Sign-out is never
automatic because the Azure CLI session is shared with other tools. If a session expires while the UI is open, a
sign-in notice appears and the app list keeps its last known data until you sign in again.

`acapilot doctor` checks the config, terminal, certificate trust, Azure CLI and Container Apps extension, sign-in,
Azure access, visible app count, log-host TLS, install/update source, and crash logs. It explains how to fix failed
checks, changes nothing, and exits with code 1 when a required fix is needed. It is the first step when setup fails.

`acapilot doctor --live [--app NAME] [--shapes FILE]` goes one step further: it reads one real app with GET requests
only (the app, its revisions and replicas, detectors, metrics and recent activity) and reports which fields Azure
sends as `null` and where the offline demo data differs from what Azure really sends. `--shapes FILE` saves the
field names and value types (never values, and free-form names such as tags are removed) so you can attach it to a
bug report. See [docs/verified.md](docs/verified.md) for what has been tried on real Azure.

## Use the app

The Apps screen opens first. A typical workflow:

The **Team policy** check reports the policy source and effective restrictions without printing policy contents.
`acapilot` reads `~/.acapilot/team-policy.toml` (or `team_policy` in config / `ACAPILOT_POLICY`; the older
`ACAPILOT_TEAM_POLICY` name is also accepted); an explicitly configured but invalid
or unavailable policy disables mutations and keeps secret values hidden, while read-only browsing remains available.

> **Guardrails, not enforcement.** The team policy file and the audit log live in your own user profile, so anyone
> who can sign in as you can edit or delete them. They keep honest mistakes out of production and leave a record for
> you and your team. They do not stop a determined user. Real access control is Azure RBAC and Azure Policy.

### Local action audit

`acapilot audit --since 7d` prints local action metadata; `:audit` opens the same recent history in the TUI.
The append-only-by-convention JSONL file is `~/.acapilot/audit.jsonl` (`ACAPILOT_AUDIT_PATH` can redirect it).
It records UTC time, the signed-in actor when available, resource/action, changed field names, policy decision, and
outcome—not values, shell arguments, tokens, or environment contents. This local file is not tamper-proof and is not a compliance-integrity record.
When the file reaches 5 MB it is rotated to `audit.jsonl.1`, then `.2` and `.3`; older files are deleted, and
`acapilot audit` reads all of them.
Azure Activity Log is complementary; Azure RBAC and Azure Policy remain the server-side authorization controls.


1. Press `g` to choose subscriptions, then `e` or `1`–`9` to choose an environment (`0` means all).
2. Press `/` to search, `f` to filter by status/environment type/region, or `p` to show only problems.
3. Move through apps with the arrow keys; the preview shows the environment, URL, revisions and top problem.
4. Press `w` for a diagnosis, `l` for logs, `d` for configuration, `Enter` for revisions and replicas, or `c` to compare.
5. Press `?` for help or `q` to quit.

### Apps screen keys

| Key | Action |
|---|---|
| `g` | Search and switch subscriptions |
| `e`, `1`–`9`, `0` | Cycle or choose an environment; `0` shows all |
| `/` | Search by app, environment, status, image or region |
| `Ctrl+P` | Search apps and available actions |
| Click a column, `s` / `S` | Sort by a column / reverse sort |
| `f` / `F` | Filter by status, environment type or region / clear filters |
| `p` | Show only apps with a problem |
| `v` | Show or hide the preview |
| `Enter`, `w`, `c`, `m`, `d`, `l` | Details, diagnosis, compare, metrics, describe, logs |
| `x` / `X` | Shell in a new terminal tab / in this terminal |
| `o` / `u` | Open the Azure portal / app URL |
| `T` | Stop a running app or start a stopped one (confirms first) |
| `:` | Command bar: `start`, `stop`, `logs`, `why`, `metrics`, `describe`, `compare`, `env`, `sub`, `problems`, `unpinned`, `all` |
| `j` / `k`, `Ctrl+D` / `Ctrl+U`, `G` / `Home` | Move, page, or jump to last/first row |
| `n`, `z`, `r` | Notifications, focus mode, refresh |
| `U` | Check for or install an update |
| `L` / `K` | Sign in / sign out |
| `?` / `q` | Help / quit |

An image marked `!` uses `:latest` or has no tag, so a restart may pull different code. `:unpinned` lists these apps.

### Diagnosis (`w`)

Diagnosis reads the app configuration, revisions (including a newest revision that never became ready), replica and
container state, recent Azure system events, and up to 300 recent output lines from each of up to six replicas. It
prioritizes restarted and not-ready replicas and reads them in parallel. Findings cover common issues such as image
pull failures, out-of-memory exits, unreadable Key Vault references, wrong ingress ports, failing probes, crash loops,
capacity or quota problems, and unpinned images.
When optional AI is enabled, `A` asks the configured provider to explain the same evidence after a confirmation.

Findings show evidence, confidence and next steps. **HIGH** means Azure state/configuration or multiple evidence
types agree; **MEDIUM** means Azure events or a large timestamped log window; **LOW** means sparse or untimestamped
output. `l` opens culprit logs, `y` copies the report, and `r` checks again. Secret values are never shown.

Live logs only reach back a few hundred lines per replica. Similar errors are grouped with counts and a time window;
the diagnosis only connects an error to a deployment when the available log window covers the deployment time. While
the diagnosis screen is open, logs are refreshed every 45 seconds and merged into an in-memory session history. That
history is not written to disk and disappears when acapilot closes. For long-term history, send environment logs to
Log Analytics.

### Compare environments (`c`)

acapilot finds the same app by name in other environments (for example `orders-api-dev` and `orders-api-uat`) and
asks you to choose when several matches exist. It compares:

| Area | Compared |
|---|---|
| Image | Image and tag for each container and init container |
| Revisions and traffic | Revision mode, traffic split, active revision count |
| Resources and scaling | CPU, memory, min/max replicas and scale rules |
| Environment variables | Names and plain values; secret references by name; secret-like values are masked and fingerprinted |
| Secrets and Key Vault | Secret names, Key Vault and identity references; never secret values |
| Networking and identity | Probe settings, ingress, exposure, IP restrictions, domains, workload profile and managed identities |

Only differences are shown by default. `a` shows all fields, `s` swaps sides, and `y` copies a report. `≈` means only
an environment name differs; `◀` and `▶` mean a value exists on one side only.

### What changed? (`D`)

Press `D` on an app (or type `:diff billing-api`) to compare two of its revisions. On the Apps list the pair is the
newest revision against the last healthy one; if the newest is healthy, it is compared with the revision before it.
On the app screen, `D` on a revision row compares that revision with the one created just before it.

It compares the template each revision was created from: image and tag, CPU and memory, min/max replicas and scale
rules, environment variables (secret references by name, secret-like values masked and fingerprinted) and probes.
`a` shows every item, `s` swaps the sides, `[` and `]` compare with an older or newer revision, and `y` copies a
report for a ticket or chat. `t` ranks the differences by how likely each is to be the cause, with the reasons shown
(for example: a new image, a variable that disappeared, an address of another service, less memory, a changed probe).
The score is a guide for where to look first, not a verdict. A change outside the template (traffic split, a restart, secret values, a Key Vault
change) does not show here; use the activity list on the metrics screen (`m`) for those.

### Hand-off: evidence bundle and postmortem draft

Press `B` on an app to copy an evidence bundle for a ticket or a colleague: the state now, the last revisions, what
changed (with the ranked suspects), recent changes from the activity log, last-hour metrics, the findings of the
diagnosis and the recent system log. It only reads. Secret values are masked, and anything that could not be read (for
example no access to the activity log) is listed at the end instead of being skipped silently.

```
acapilot report billing-api                 # postmortem draft, printed
acapilot report billing-api -e prod --evidence --out billing-evidence.md
```

The postmortem draft fills in the timeline, the candidate causes and the evidence, and leaves `TODO` for what only a
person can write. Candidate causes are marked as not confirmed. `-e` picks the environment when several apps share a
name, and `--out` never overwrites an existing file.

### Metrics, changes, details and logs

The Apps preview shows last-hour CPU, memory, requests and latency after the cursor rests on an app. Press `m` for
metrics and changes: Azure Monitor data for 1, 6 or 24 hours, plus Azure activity-log updates, restarts, starts and
stops from the last 90 days. Results are read for the selected app, cached for a minute, and skipped while Azure is
throttling. The Reader role includes access to these metrics and activity-log entries.

Press `Enter` to inspect revisions, traffic and replicas. `R` restarts the selected app's active revision or the
selected revision in details, after confirmation. Success is reported only after the expected new ready replicas
appear (up to three minutes); read-only environments block restarts.

`T` or `:start <app>` / `:stop <app>` changes app power state after confirmation and needs Contributor on the app.
In app details, tab 4 edits environment variables: `e` edits, `a` adds, and `Ctrl+Z` reverts. Only plain values can
be changed; secret-backed variables stay in secrets. acapilot shows the exact changes before Azure creates a new
revision. Read-only environments block these actions.

In logs, `/` searches text or `re:pattern`, `&text` filters matching lines, `1`–`4` select severity, `a` switches
between app/system sources, and `e` shows errors only. `f`, `End` or `G` resumes following; scrolling up pauses it.
Use `t` to jump to a time, `m` to insert a marker, `y` to copy, `Y` to copy masked Markdown, or `s` to save visible
lines to `./acapilot-logs/` (saved lines are not masked). Lines are tagged **App/System** and **OUT/ERR/STS**.

## Permissions and safety

Browsing, status, describe, diagnosis and logs need **Reader** on subscriptions or resource groups. Restart requires
`Microsoft.App/containerApps/revisions/restart/action`; shell requires
`Microsoft.App/containerApps/containers/exec/action`; viewing secret values requires permission to list secrets.
Azure RBAC and Azure Policy remain authoritative.

Environment names containing `prd`, `prod` or `production` are read-only by default. Actions always ask for
confirmation. Secret values remain masked unless explicitly revealed; set `show_secrets = false` to disable reveal.
Use `--read-only` to block restarts, shells and secret values everywhere.

See [SECURITY.md](SECURITY.md) for what is stored and masked, release verification, shared-machine install security,
and vulnerability reporting.

## Configuration

Create a starter config with `acapilot --write-config`. The default path is `~/.acapilot/config.toml`; command-line
options override file settings.

```toml
subscriptions = []                  # empty means all; names or IDs narrow scope
env = "dev"                          # start filtered to matching environments
refresh = 30                         # seconds between app-list refreshes (minimum 10)
status_refresh = 300                 # seconds between healthy revision checks
parallel = 4                         # concurrent Azure calls (maximum 32)
read_only = ["*prd*", "*prod*"]      # block changes and shell in matching environments
check_updates = true
update_source = 'C:\packages\acapilot'
ca_bundle = 'C:\certs\approved-ca.pem' # optional; system trust is the default
glyphs = "auto"                      # auto | unicode | safe
columns = ["status", "name", "replicas", "detail"]
remember_view = true
theme_preset = "default"             # default | high-contrast | mono | nord | dracula | gruvbox | solarized
```

Other settings include `logs`, `exec`, `shell`, `show_secrets`, `theme` and `pipelines`. `NO_COLOR` selects the
monochrome theme.

Press `ctrl+t` (or type `:theme nord`) to change the theme without leaving the app. The choice is saved as
`theme_preset` and the screen redraws with it; your sign-in, filters and selection are kept.

Themes (`--theme NAME` or `theme_preset`): `default`, `high-contrast`, `mono`, and the dark presets `nord`,
`dracula`, `gruvbox` and `solarized`. Individual colours can still be overridden in `[theme]`. The font is your
terminal's: choose it in the terminal's own settings (a monospaced font with box-drawing characters, such as Cascadia
Mono or JetBrains Mono, looks best). `glyphs = "safe"` switches the borders and charts to characters every font has. `--fresh` starts without restoring the remembered filters, sort or selection.

**Terminal characters.** Consolas and Lucida Console may not draw thin box/chart characters. `glyphs = "safe"` uses
characters those fonts support; `auto` selects safe glyphs on Windows and Unicode elsewhere. Windows Terminal with
Cascadia Mono can use `glyphs = "unicode"` for finer charts.

**Logs and certificates.** `logs = "auto"` tries the live REST stream, Log Analytics, then the Azure CLI; `la` uses
Log Analytics only (typically 2–5 minutes behind and requires Log Analytics Reader on the workspace). Certificate
verification stays enabled. On Windows, `acapilot fix-certs` exports trusted OS certificates to
`~/.acapilot/ca-bundle.pem`, updates config and tests Azure connectivity; `--check` tests without changing anything.
Use `acapilot export-ca` to export without configuring, or supply an approved PEM with `--ca-bundle`, `ca_bundle` or
`ACAPILOT_CA_BUNDLE` (`REQUESTS_CA_BUNDLE` is also supported). Never disable TLS verification.

**Deployment names.** The `BY` column prefers an app's `deployedBy` tag. Otherwise, it gradually checks recent
activity-log entries for apps on screen; pipelines show `CI` and managed identities `MI`. Use `[pipelines]` to map a
service-principal GUID (or its first eight characters) to a readable pipeline name.

**The NOTE column.** It is empty when everything is normal. It shows a message only when something needs your
attention for that app: progress of a restart, start or stop you began (for example "restarting... 1/2 ready"),
"cached status; refreshing" or "last known status; Azure was busy" when the row shows older data, or the first part
of the error when an app could not be read. On a wide terminal the TAG and APP columns widen to show their whole
value, and NOTE keeps the space that is left.

### AI explanation (optional)

Off by default. When enabled, `A` on the diagnosis screen (`w`) asks an AI model to explain the same evidence the
rules already found. It asks for confirmation first, the answer is marked **unverified**, and the model can never run
an action.

**Where to change it.** Everything is in your config file, `~/.acapilot/config.toml` (create it with
`acapilot --write-config`, or point to another file with `--config`). Edit the file and restart acapilot; mistakes
such as a misspelt setting or a provider other than `ollama` / `groq` are reported by `acapilot doctor` and the
defaults are used instead.

```toml
[ai]
enabled = true                       # false (default) = the A key does nothing
provider = "ollama"                  # ollama | groq

[ai.ollama]
url = "http://localhost:11434"       # http or https; no user name or password in the URL
model = "llama3.1"                   # a model you have pulled; list them with: ollama list

[ai.groq]
model = "openai/gpt-oss-120b"        # a model name from your Groq account
```

| Setting | Default | What it does |
| --- | --- | --- |
| `[ai] enabled` | `false` | Opt in. Nothing is sent anywhere while this is `false`. |
| `[ai] provider` | `"ollama"` | Which provider the `A` key uses: `ollama` (local or your own server) or `groq` (cloud). |
| `[ai.ollama] url` | `http://localhost:11434` | Address of the Ollama server. Change it to use a shared server, for example `https://ollama.example.invalid`. |
| `[ai.ollama] model` | `"your-local-model"` | The model to ask. Set the name of a model you have pulled; the default is only a placeholder and will fail at the server. |
| `[ai.groq] model` | `openai/gpt-oss-120b` | The Groq model to ask. |
| `GROQ_API_KEY` (environment variable) | none | The Groq key. Set it in your user environment (PowerShell: `setx GROQ_API_KEY "..."`, then open a new terminal). It is never read from `config.toml`, so it cannot be committed by accident. |

**What is sent.** A small, cleaned summary: the app name, environment and status, the latest and ready revision names,
up to 12 findings with their title, detail and up to 6 short evidence lines each, and notes about what could not be read.
Passwords, tokens, keys and connection strings are masked and every field is cut to a short length first. Never sent:
the app's raw configuration or revision templates, environment variable values, secrets, or full logs. With Ollama on
`localhost` nothing leaves your machine; with Groq (or an Ollama server elsewhere) the summary goes to that service, so
check that it is allowed for your data.

**Team policy.** A team policy file can block AI for everyone or limit it to named providers
(`[ai] enabled = false`, or `allow = ["ollama"]` / `deny = ["groq"]`; deny wins). A policy can only restrict: it can
not turn AI on when your own config has it off. See the team policy section above.

**Changing it later (for maintainers).** Settings and defaults live in `src/acapilot/config.py` (`AIConfig`, the sample
config text and the `[ai]` checks). Provider code lives in `src/acapilot/ai.py`: the Groq endpoint
(`GroqProvider.endpoint`), the request timeout (`TIMEOUT`, 90 seconds), the size limits (`MAX_TEXT`, `MAX_ITEMS`), the
instructions sent to the model (`SYSTEM_PROMPT`) and the list of providers (`create_provider`). To add a provider,
add a class in `ai.py`, add its name in `create_provider` and in the `[ai]` checks in `config.py`, add its keys to
`AIConfig` and the sample config, and document it here.

### Command-line reference

```text
acapilot [options]
  -e, --env TEXT             Start filtered to matching environments
  -s, --subscription VALUE   Limit subscriptions; repeatable
      --refresh SECONDS      Refresh interval (minimum 10)
      --parallel N           Concurrent Azure calls (maximum 32)
      --logs auto|rest|la|az Choose log source
      --glyphs auto|unicode|safe
      --theme default|high-contrast|mono|nord|dracula|gruvbox|solarized
      --fresh                Do not restore the remembered list view
      --exec auto|window|inline
      --shell COMMAND        Shell for container exec
      --update-source SOURCE Package source for updates
      --no-update-check      Skip startup update check
      --read-only            Block restarts, shells and secret values
      --config PATH          Use another config file
      --write-config         Create a starter config and exit
      --debug [PATH]         Write an Azure-call debug log
      --mock                 Use offline sample data
      --doctor               Check setup and exit (same as: acapilot doctor)
      --live [--app NAME] [--shapes FILE]
                             With doctor: read one real app (GET only) and compare with the demo data
      --login / --logout     Manage Azure CLI sign-in and exit
      --version              Print the version

acapilot doctor
acapilot fix-certs [--check]
acapilot export-ca [--output PATH]
acapilot report APP [-e ENV] [--evidence] [--out FILE]
```

### Environment variables

| Variable | What it does |
| --- | --- |
| `ACAPILOT_CONFIG` | Path of the config file (same as `--config`). |
| `ACAPILOT_POLICY` / `ACAPILOT_TEAM_POLICY` | Path of the policy files (see Permissions and safety). |
| `ACAPILOT_AUDIT_PATH` | Where the local audit log is written. |
| `ACAPILOT_CA_BUNDLE` | Extra CA certificate bundle for corporate proxies. |
| `ACAPILOT_CRASH_DIR` | Folder for crash reports (default `~/.acapilot/crash`). |
| `ACAPILOT_VIEW_STATE` | File that remembers sort, filter and view choices. |
| `ACAPILOT_MOCK_NULLS` | With `--mock`, answer the way real Azure does (`null` for empty lists). |
| `ACAPILOT_MOCK_SLOW` | With `--mock`, slow every simulated call down by this factor. |
| `ACAPILOT_NO_WATCHDOG` | Set to `1` to turn off the hang report (see Troubleshooting). |
| `ACAPILOT_STALL_SECONDS` | How long the screen must be stuck before a hang report is written (default 3). |
| `ACAPILOT_STATIC` | Fixed clock and no animation; used by the snapshot tests. |

## How it works

```mermaid
flowchart LR
    U([You]) -->|keys| TUI["acapilot · Textual UI"]
    TUI --> CRED["Azure CLI session · az login"]
    CRED --> RG["Azure Resource Graph · app inventory"]
    CRED --> ARM["ARM REST API · revisions, replicas, config"]
    CRED --> LOG["Container Apps logs · app and system"]
    LOG -. fallback .-> AZ["az containerapp logs show"]
    RG --> TUI
    ARM --> TUI
    LOG --> TUI
    TUI -->|x| EXEC["az containerapp exec"]
```

acapilot gets tokens from Azure CLI through `AzureCliCredential`; it never sees or stores your password. One
Resource Graph query lists apps across selected subscriptions. Revision status refreshes on change, every minute for
apps with problems, and every five minutes for healthy apps by default. A tenant/user/subscription-scoped inventory
cache can render immediately while Azure refreshes; it expires after 30 days and contains no revision templates,
environment values or secrets. Details, diagnosis and logs load on demand in background workers. If Azure throttles,
acapilot reduces parallel calls and keeps the last known status. If the live log endpoint is blocked, it falls back
to `az containerapp logs show` with TLS verification still enabled.

Optional AI: a confirmed request (`A` on the diagnosis screen) sends a minimized, sanitized evidence summary to the
configured Ollama or Groq provider. AI is off by default, the output is advisory, and no action can be triggered by it.

## Updating

When an update is available, the header shows the new version and `U`. Confirming closes acapilot and starts the
Chocolatey upgrade in an administrator window. Start acapilot again afterwards. Press `U` when no update is shown
to check the configured source now.

| Install type | Upgrade |
|---|---|
| Chocolatey via `install.ps1` | Put the new `.nupkg` in the package folder and press `U`, or run `install.ps1` from the new zip |
| Portable | Run `install.ps1 -Portable` from the new zip |
| Source / pip | Pull changes and reinstall with `python -m pip install -e ".[dev]"`, or rerun the pip install command |

Versions restarted at 0.1.0; a 0.9.x installation will not offer 0.1.x through `U`. Run the 0.1.0 installer once;
it moves old 0.9.x packages into `retired-0.9\` instead of deleting them.

Each release is also pushed to the GitHub Packages NuGet feed. Downloading requires a personal access token (classic)
with only `read:packages`:

```powershell
choco source add -n acapilot-github -s "https://nuget.pkg.github.com/andetejas/index.json" -u <github-user> -p <token>
choco install acapilot -y --source acapilot-github
```

An internal feed can be configured with repository secrets `INTERNAL_FEED_URL` and `INTERNAL_FEED_API_KEY`.
acapilot is not published to the public Chocolatey Community Repository or nuget.org.

## Troubleshooting

**The screen hangs or stops responding.** If the screen is stuck for more than 3 seconds, acapilot writes a
`stall-<time>.log` file next to the crash logs (`~/.acapilot/crash`, ten are kept) and tells you where it is once the
screen recovers. It records where acapilot itself was stuck (stack frames only), the last Azure calls with names and
ids removed, and a few counts. It never records log lines or data from your container apps. Attach the file to an
issue. `ACAPILOT_NO_WATCHDOG=1` turns it off.

| Symptom | What to try |
|---|---|
| Setup or anything else is failing | Start with `acapilot doctor`; it checks setup and suggests fixes |
| "Not signed in", sign-in expired or empty list | Press `L` or run `acapilot --login`, then check `az account list` |
| Unexpected error | Attach the crash log named by acapilot from `~\.acapilot\crash\` to an issue |
| One subscription fails | Other subscriptions remain visible; check the failed-subscription notice and access |
| Azure is throttling | acapilot backs off; if it persists, increase `status_refresh` or lower `parallel` |
| Certificate error in logs | Check OS trust for the approved proxy CA; use `acapilot fix-certs` or configure an approved PEM |
| `?` boxes in charts or scroll bars | Set `glyphs = "safe"` or use Windows Terminal with Cascadia Mono |
| `U` cannot find a package | Check `update_source`; `U` reports which source it checked |
| `U` on a 0.9.x build offers no 0.1.x | Run `install.ps1` from the 0.1.0 zip once; see [Updating](#updating) |
| Still stuck | Run `acapilot --debug`, review the log for sensitive data, then attach it to an [issue](https://github.com/andetejas/acapilot/issues) |

Unexpected errors produce a crash log with no local variables; token-, key- and password-like strings are masked.
Only the last 10 crash logs are kept. Azure errors in one subscription do not hide apps from other subscriptions.

## Development and releases

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, tests, packaging and pull-request expectations. The
test suite includes offline UI tests using the same sample data as `--mock`. Static SVG baselines are compared on
Linux with Python 3.13; refresh them with `pytest -m snapshot --snapshot-update` and review the SVG diff.

The app is Python 3.10+. The Windows executable is built with PyInstaller; packages use Chocolatey/NuGet and
PowerShell. CI runs tests on Windows and Linux. Each merge to `main` selects a patch version by default; add
`[minor]` or `[major]` to the pull request title to select that version bump. The release workflow tests and builds
the Windows executable, package, zip and SBOM before a separate publish job signs build provenance and publishes
the release.

GitHub Dependabot checks Python dependencies and Actions daily. The supported test matrix and a nightly dependency
audit also run against `main`. After changing dependencies, run `scripts/lock-deps.sh` and commit
`requirements/*.txt`; updates are reviewed rather than auto-merged.

## License

MIT — see [LICENSE](LICENSE). Bundled third-party components keep their own licences: see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Community files: [Code of Conduct](CODE_OF_CONDUCT.md),
[Governance](GOVERNANCE.md), [Support](SUPPORT.md).
