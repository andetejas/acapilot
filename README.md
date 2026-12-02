# acapilot

<p align="center">
  <img src="assets/acapilot.svg" width="112" alt="ACAPILOT cloud and container mark">
</p>

**A fast, keyboard-driven terminal UI for Azure Container Apps.** See every app across your subscriptions and
environments at a glance, find out *why* an app is failing, stream its logs, inspect its configuration and open a
shell in a container — without clicking through the Azure portal.

[![CI](https://github.com/andetejas/acapilot/actions/workflows/ci.yml/badge.svg)](https://github.com/andetejas/acapilot/actions/workflows/ci.yml)
[![Release](https://github.com/andetejas/acapilot/actions/workflows/release.yml/badge.svg)](https://github.com/andetejas/acapilot/actions/workflows/release.yml)
[![Latest release](https://img.shields.io/github/v/release/andetejas/acapilot)](https://github.com/andetejas/acapilot/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

If you know [k9s](https://k9scli.io) for Kubernetes, acapilot is the same idea for Azure Container Apps.

> acapilot is an independent open-source project. It is not made, endorsed or supported by Microsoft; "Azure" is a
> trademark of Microsoft Corporation.

## Contents

- [What it does](#what-it-does)
- [Languages and technology](#languages-and-technology)
- [Install (team members)](#install-team-members)
- [Sign in and start](#sign-in-and-start)
- [How to use it](#how-to-use-it)
- [How it works](#how-it-works)
- [Configuration](#configuration)
- [Updating](#updating)
- [Versioning and releases](#versioning-and-releases)
- [Daily maintenance](#daily-maintenance)
- [Contributing](#contributing)
- [Troubleshooting](#troubleshooting)
- [Permissions and safety](#permissions-and-safety)
- [License](#license)

## What it does

| Area | What you get |
|---|---|
| **App list** | Every container app in the selected subscriptions, with a status symbol (● UP, ◌ DEPLOYING, ▲ REV-FAIL, ✖ FAILED, …), image tag, replicas, region and deployment time. Search, filter by status / environment type / region, or show only problems. |
| **Why is it failing?** (`w`) | A plain-language diagnosis built from revisions, replicas, Azure system events and the error output of all replicas, with evidence, a confidence level and next steps. Error counts always say which log window they cover. |
| **Compare environments** (`c`) | The same app in two environments (DEV ↔ UAT) side by side: image, revisions and traffic, CPU/memory, scaling, environment variables, Key Vault references, probes, ingress and identity. Secret values are never read or shown. |
| **Logs** (`l`) | App output and Azure system events in one stream, each line tagged **App/System** and **OUT/ERR/STS**, like the portal. Filter, pause, mark, copy and save. |
| **Describe** (`d`) | Configuration of an app or revision in tabs, with secrets masked. |
| **Revisions and replicas** (`Enter`) | Active and inactive revisions, traffic split, replicas and containers; restart a revision. |
| **Shell** (`x`) | `az containerapp exec` into a container, in a new terminal tab or the current one. |
| **Self-update** (`U`) | Checks the team's package folder or feed and upgrades with Chocolatey. |

Everything is read-only unless you ask for an action, and production-like environments are read-only by default.

## Languages and technology

acapilot is written in **Python** (3.10 or newer). The Windows installer and packaging scripts are **PowerShell**.

| Layer | Technology | Used for |
|---|---|---|
| Language | Python 3.10+ | The whole application |
| Terminal UI | [Textual](https://textual.textualize.io) and [Rich](https://rich.readthedocs.io) | Screens, tables, keyboard bindings, colours |
| Azure sign-in | [Azure CLI](https://learn.microsoft.com/cli/azure/) + [azure-identity](https://pypi.org/project/azure-identity/) (`AzureCliCredential`) | Reuses your `az login`; acapilot stores no passwords or tokens |
| Azure data | [Azure Resource Graph](https://learn.microsoft.com/azure/governance/resource-graph/) and the [ARM REST API](https://learn.microsoft.com/rest/api/containerapps/) via `requests` | One query lists all apps; REST reads revisions, replicas, logs |
| Config | TOML (`tomllib` / `tomli`) | `~/.acapilot/config.toml` |
| Windows build | [PyInstaller](https://pyinstaller.org) | A single `acapilot.exe`, no Python needed on the user's machine |
| Packaging | [Chocolatey](https://chocolatey.org) / NuGet `.nupkg`, PowerShell | Install, upgrade and uninstall on Windows |
| Tests and lint | pytest, ruff | Unit tests and offline UI tests with sample data |
| CI/CD | GitHub Actions | Tests on Windows and Linux, automatic versioning, build and release |

## Install (team members)

**Windows (recommended).** Each release publishes one download, `acapilot-X.Y.Z-windows.zip`, with a `.sha256`
checksum. The zip holds the Chocolatey package (with `acapilot.exe` inside), `install.ps1` and `INSTALL.txt`.

1. Download the zip from the [latest release](https://github.com/andetejas/acapilot/releases/latest) and extract it.
2. In the extracted folder run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

3. When asked **Where should acapilot packages be stored?** press Enter for `C:\packages\acapilot`, or give the
   team's shared folder, for example `\\fileserver\tools\acapilot`. Approve the administrator (UAC) prompt.

The installer copies the package into that folder, registers it as the Chocolatey source `acapilot-local`, installs
acapilot into `C:\ProgramData\acapilot` (on `PATH`) and saves the folder as `update_source` in
`~\.acapilot\config.toml`, so `U` looks there for new versions. Unattended:
`.\install.ps1 -PackageDir \\fileserver\tools\acapilot -Yes`.

Without Chocolatey the installer offers a **portable** install into `%LOCALAPPDATA%\Programs\acapilot`; portable
copies are upgraded by running `install.ps1` from the next zip.

The installer locks the package folder and `C:\ProgramData\acapilot` so only administrators can change them (other
users can read and run). On a shared host this stops a standard user from planting a package or DLL that an
administrator later runs. Add `-KeepFolderPermissions` to leave an existing folder as it is; see
[SECURITY.md](SECURITY.md#install-folders-shared-machines).

**Verify a download.** Every release carries a `.sha256` checksum, a signed GitHub build provenance for the zip,
the package and `acapilot.exe`, and an SBOM (`acapilot-X.Y.Z-sbom.cdx.json`) listing every component inside:

```powershell
Get-FileHash .\acapilot-X.Y.Z-windows.zip                                  # compare with the .sha256 file
gh attestation verify .\acapilot-X.Y.Z-windows.zip -R andetejas/acapilot   # built by this repository's workflow
```

Until the executable is Authenticode-signed, Windows SmartScreen may show an "Unknown publisher" warning.

Uninstall with `choco uninstall acapilot -y`; your Azure CLI login and config file are kept.

**macOS, Linux or WSL** (runs from source):

```bash
python3 -m pip install "git+https://github.com/andetejas/acapilot.git"
acapilot
```

### No administrator rights (Azure Virtual Desktop, locked-down laptops)

acapilot runs fine for your user alone; nothing needs admin rights:

1. **Azure CLI without admin:** download the ZIP package from <https://aka.ms/installazurecliwindowszipx64>,
   extract it (for example to `%LOCALAPPDATA%\Programs\azure-cli`) and add its `bin` folder to your *user*
   PATH: Start → "Edit environment variables **for your account**" → Path → New. Open a new terminal and check
   `az --version`.
2. **acapilot for your user:** in the extracted release zip run

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -Portable
   ```

   It copies `acapilot.exe` to `%LOCALAPPDATA%\Programs\acapilot` and adds that folder to your user PATH.
   Without `-Portable`, a non-admin run now offers this option instead of failing at the UAC prompt.
3. Open a new terminal and run `acapilot doctor`, then `acapilot --login` and `acapilot`.

If scripts are blocked by policy, do it by hand: rename `acapilot.X.Y.Z.nupkg` to `.zip`, extract it, copy
`tools\acapilot.exe` to `%LOCALAPPDATA%\Programs\acapilot` and add that folder to your user PATH.
If Windows refuses to start the exe ("blocked by your administrator"), AppLocker or Defender Application Control
blocks programs in your profile; ask IT to allow it, or run acapilot from Python (`python -m acapilot`) where
Python is permitted. Per-user copies upgrade by running `install.ps1 -Portable` from the next zip; `U` shows
the download link. The installer stages and atomically replaces the executable; if Windows reports it is still in
use, close acapilot and rerun the installer. A failed replacement leaves the existing copy intact.

### Setting it up for a team of 10-20

A simple, reliable setup that needs no package server:

1. One person (the release owner) downloads each new release zip and runs `install.ps1` with the shared folder,
   for example `\\fileserver\tools\acapilot`. That puts the new `.nupkg` in the folder.
2. Everyone else runs `install.ps1` once with the same folder.
3. From then on, when a new package lands in the shared folder, each person sees `↑ 0.1.x · U` in the header and
   presses `U` to upgrade.

Alternatives: each release is also published to this repository's GitHub Packages NuGet feed, and the release
workflow can push to your own internal feed (see [Updating](#updating)).

## Sign in and start

acapilot uses the Azure CLI session, so install the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli)
first.

```powershell
az --version          # check the Azure CLI is installed
acapilot doctor       # check that everything acapilot needs is in place
acapilot audit --since 7d  # review recent local action metadata
acapilot --login      # sign in (runs az login), then exit
acapilot              # start
acapilot --mock       # try it with offline sample data, no Azure needed
```

Inside the app, `L` signs in again and `K` signs out. Sign-out is never automatic, because the Azure CLI session is
shared with your other tools. When the sign-in expires while acapilot is open, a red **sign-in expired · press L**
badge appears in the status bar and the list keeps its last known data until you sign in again.

### acapilot doctor

`acapilot doctor` checks everything acapilot depends on, one line each, and says how to fix what is wrong:
the config file (unknown settings, wrong types), proxy and OS certificate trust, Azure CLI version and the
`containerapp` extension, sign-in, access to Azure and the subscription filter, how many container apps you can
see, the ACA log-host TLS handshake, Chocolatey and the update folder (and whether a newer version is waiting there),
the terminal, and any crash logs. It only reads, never changes anything, and exits with code 1 when something must
be fixed. It is the
first thing to run when acapilot does not work for a teammate.

The **Team policy** check reports the policy source and effective restrictions without printing policy contents.
`acapilot` reads `~/.acapilot/team-policy.toml` (or `team_policy` in config / `ACAPILOT_POLICY`; the older
`ACAPILOT_TEAM_POLICY` name is also accepted); an explicitly configured but invalid
or unavailable policy disables mutations while read-only browsing remains available.

### Local action audit

`acapilot audit --since 7d` prints local action metadata; `:audit` opens the same recent history in the TUI.
The append-only-by-convention JSONL file is `~/.acapilot/audit.jsonl` (`ACAPILOT_AUDIT_PATH` can redirect it).
It records UTC time, the signed-in actor when available, resource/action, changed field names, policy decision, and
outcome—not values, shell arguments, tokens, or environment contents. This local file is not tamper-proof and is not a compliance-integrity record.
Azure Activity Log is complementary; Azure RBAC and Azure Policy remain the server-side authorization controls.

```text
✔ PASS  Azure CLI                2.64.0 at C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd
✔ PASS  Azure sign-in            you@example.com · default subscription DEMO-NONPROD
✖ FAIL  Azure access             Network error: SSLError certificate verify failed
                                 → Check that the AVD trusts its corporate proxy CA. Ask IT to deploy it to
                                   the Windows trusted root store, or run `acapilot fix-certs` (certificate checks stay on).
```

### When something goes wrong

- **Unexpected error:** acapilot saves a crash log in `~\.acapilot\crash\` (the last 10 are kept) and shows a
  short message with its path instead of a Python traceback. The log has no local variables, and anything that
  looks like a token, key or password is masked. Attach it to an issue.
- **One subscription fails** (no access, disabled): the apps of the other subscriptions are still listed, with a
  **1 subscription failed** badge and a notice that names it.
- **Azure stops answering:** a refresh that takes more than 3 minutes is abandoned and started again; the list
  keeps its last known data meanwhile.
- **A typo in the config file** never stops acapilot: the setting falls back to its default and a notice says
  which one (details with `acapilot doctor`).

## How to use it

acapilot opens on the **Apps** screen. A typical session:

1. `g` — pick the subscription(s). Type to search a long list.
2. `e` or `1`–`9` — choose an environment (`0` for all).
3. `/` to search, `f` for filter pills (Status, Environment type, Region), `p` for problems only.
4. Arrow keys to select an app; the **preview panel** below the list shows its environment, URL, revisions,
   deployment time and the top problem, if any.
5. `w` — *why is it failing?* `l` — logs. `d` — describe. `Enter` — revisions and replicas. `x` — shell.
6. `?` — every key. `q` — quit.

### Apps screen keys

| Key | Action |
|---|---|
| `g` | Search and switch subscription |
| `e`, `1`–`9`, `0` | Cycle / choose an environment, or all |
| `/` | Search by app, environment, status, image or region |
| `Ctrl+P` | Search apps and available app actions |
| Click a column header | Sort by that column; click again to reverse |
| `s` / `S` | Cycle sort columns / reverse the current sort |
| `f` / `F` | Filters (status, environment type, region) / clear search and filters |
| `p` | Only apps with a problem |
| `v` | Show or hide the preview panel |
| `Enter` | App details: revisions and replicas |
| `w` | Why is it failing? |
| `c` | Compare with the same app in another environment |
| `m` | Metrics (1h / 6h / 24h) and who changed the app |
| `d` | Describe |
| `l` | Logs |
| `x` / `X` | Shell in a new terminal tab / in this terminal |
| `o` / `u` | Open in the Azure portal / open the app's URL |
| `T` | Stop a running app / start a stopped one (confirms first) |
| `:` | Command bar: `start <app>`, `stop <app>`, `logs <app>`, `why <app>`, `metrics`, `describe`, `compare`, `env <x>`, `sub <x>`, `problems`, `unpinned`, `all` (Tab completes) |
| `j` / `k`, `Ctrl+D` / `Ctrl+U`, `G` / `Home` | Move down / up, half page, last / first row |
| `n` | Recent notifications |
| `z` | Focus mode: hide the header and preview |
| `!` after a TAG | The image uses `:latest` or no tag, so a restart can pull different code; `:unpinned` lists these apps |
| `r` | Refresh now |
| `U` | Check for a new version, or install the one found |
| `L` / `K` | Sign in / sign out |
| `?` / `q` | Help / quit |

### Why is it failing? (`w`)

acapilot reads the app's configuration, its revisions (including a newest revision that never became ready),
replica and container state, recent Azure system events, and the last 300 lines of container output from every
replica (up to 6, restarted and not-ready ones first, read in parallel). It then lists findings, most severe first,
each with its evidence, a **confidence** and what to try next.

It recognises, among others: images that cannot be pulled, containers out of memory, Key Vault secrets that cannot
be read, apps not listening on the ingress target port, failing health probes, crash loops, missing capacity or
quota, probes pointing at a different port than ingress, and images that are not pinned (`:latest` or no tag;
shown as information, not a failure). On this screen `l` opens the logs of the culprit
container, `y` copies the report for a ticket or chat, and `r` checks again. Secret values are never shown.

**Honest about live logs.** Live log tails only reach back a few hundred lines per replica, so:

- Similar error lines are grouped with a count and first/last time, e.g.
  `×147 Timeout after 30000ms calling pricing-api (first 13:20, last 13:29 IST, 3 replicas)`, and the finding
  says which window the count covers ("in the last 600 lines from 2 replicas, since 21 Sep 13:20 IST").
- "Started after the deployment" is only claimed when the log window reaches back past the newest revision's
  creation time. Otherwise acapilot says it cannot tell.
- While the screen is open, acapilot reads the tails again every 45 seconds and merges them into an in-memory
  history for this session (duplicates removed). Nothing is written to disk; it is gone when acapilot closes.
- A restarted container's crash output is usually gone from the live stream; the restart count and exit code
  (read from Azure) are the stronger evidence there. For real history, send the environment's logs to
  Log Analytics.

**Confidence** follows the kind of evidence: **HIGH** for Azure's own state or configuration (or two kinds of
evidence agreeing), **MEDIUM** for Azure system events or container output from a large, timestamped window, and
**LOW** for a few log lines or lines without timestamps.

### Compare environments (`c`)

Select an app and press `c`. acapilot finds the same app in other environments by name, ignoring environment
words such as `dev`, `uat` or `prd` (`orders-api-dev` matches `orders-api-uat`), and asks which one when there are
several. Both apps' configuration is read (one call each) and lined up:

| Area | Compared |
|---|---|
| Image | Image and tag of every container (and init container) |
| Revisions & traffic | Revision mode, traffic split, number of active revisions |
| CPU & memory | Per container |
| Scaling | Min/max replicas and every scale rule |
| Environment variables | Names and plain values; secret references by name; values that look like secrets are masked and compared by fingerprint only |
| Secrets & Key Vault | Which secrets exist, which Key Vault and identity each one uses (never the value) |
| Health probes, ingress, identity | Probe paths/ports/timing, exposure, target port, IP restrictions, custom domains, workload profile, managed identities, registry pull identity |

`≠` marks a real difference, `◀`/`▶` an item that exists on one side only, and `≈` a value that differs only by
the environment name (`https://pricing-dev…` vs `https://pricing-uat…`), which is usually expected. Only
differences are shown; `a` shows every item, `s` swaps the sides and `y` copies the differences for a ticket.

### Metrics and changes (`m`)

Rest the cursor on an app for a moment and the preview adds a **Last hour** line: small charts of CPU, memory,
requests and latency (and restarts, when there were any). Press `m` for the full view:

- **Metrics** from Azure Monitor: CPU, memory, requests, latency, replicas and restarts, each as a text chart with
  the latest value, average and maximum. `1`, `2` and `3` switch between the last hour, 6 hours and 24 hours.
- **Changes** from the Azure activity log for the last 90 days: who updated, restarted, started or stopped the
  app, when (IST), and whether it succeeded. Pipelines show as `pipeline (service principal …)`, managed
  identities as `managed identity …`.

Metrics and changes are read only for the app you select (one call each), are reused for a minute, and are skipped
while Azure is throttling, so they do not add to the fleet-wide refresh. Reading them needs the Reader role, which
includes Azure Monitor metrics and the activity log.

### App details and logs

In the app list, `R` restarts the selected app's active revision after confirmation. In app details, `R` restarts
the selected revision after confirmation. Both screens show persistent progress and retain the result; acapilot
confirms success only after it sees the expected number of new ready replicas, with a 3-minute timeout.
Read-only environments still block restarts.

**Start and stop.** `T` stops a running app (replicas go to zero, the configuration is kept) or starts a stopped one,
on the app list and in app details; `:start <app>` / `:stop <app>` do the same. It needs the Contributor role on the
app and is blocked in read-only environments like a restart.

**Environment variables.** In app details, tab 4: `e` edits the selected variable, `a` adds one, `Ctrl+Z` reverts the
last change. Only plain values can be changed; variables that come from a secret stay in the app's secrets. A review
screen lists the exact differences first, and Azure then creates a new revision (in single-revision mode it replaces
the old one). Read-only environments block editing.

| Log key | Action |
|---|---|
| `/` | Search: text or `re:pattern`; `&text` shows only matching lines; empty clears |
| `n` / `N` | Next / previous match (follow pauses) |
| `1`-`4` | Level chips: ALL / ERR / WARN / INFO (click works too) |
| `a` | App output + system events / app only / system only |
| `e` | Errors only |
| `f`, `End`, `G` | Resume following (scrolling up pauses it and counts new lines) |
| `J` | Show JSON lines as `ERROR message key=value` |
| `t` | Jump to a time (HH:MM, IST) |
| `m` | Insert a marker |
| `w` | Wrap long lines |
| `y` / `s` | Copy visible lines / save them to `./acapilot-logs/` (not masked) |
| `Y` | Copy visible lines as Markdown for an incident chat (tokens, keys and passwords masked) |
| `c` | Clear the view |
| Mouse drag + `Ctrl+C` | Copy a selection |
| `Esc` | Stop and go back |

Each line starts with its source (**App** or **System**) and stream (**OUT**, **ERR** or **STS**); timestamps read
`YYYY-MM-DD HH:MM:SS`.

## How it works

```mermaid
flowchart LR
    U([You]) -->|keys| TUI["acapilot<br/>Textual UI"]
    TUI --> CRED["Azure CLI session<br/>(az login)"]
    CRED --> RG["Azure Resource Graph<br/>one query: all apps"]
    CRED --> ARM["ARM REST API<br/>revisions · replicas · config"]
    CRED --> LOG["Log stream<br/>app output + system events"]
    LOG -. fallback .-> AZ["az containerapp logs show"]
    RG --> TUI
    ARM --> TUI
    LOG --> TUI
    TUI -->|x| EXEC["az containerapp exec<br/>(shell)"]
```

1. **Sign-in.** acapilot asks the Azure CLI for a token (`AzureCliCredential`). It never sees or stores your password.
2. **List.** Every `refresh` seconds (default 30), one Azure Resource Graph query returns all container apps in the
   selected subscriptions, joined with their managed environments.
3. **Status.** Revisions are read with the ARM REST API only when an app changed, every minute for apps with a
   problem, and every `status_refresh` seconds (default 300) for healthy ones. This keeps Azure calls low and avoids
   throttling (HTTP 429). If Azure throttles anyway, acapilot halves its parallel calls, keeps the last known status
   and says so in the status bar.
4. **Fast startup.** A small local cache can show the last app inventory immediately while Azure refreshes it. Cached
   rows are marked as old until confirmed. The cache is scoped to the signed-in tenant, user and subscription filter;
   it contains no revision templates, environment values or secrets and expires after 30 days.
5. **Screens.** Details, describe, diagnosis and logs load on demand in background threads, so the UI never blocks.
   App details follow a restart or deployment while it is changing, then stop polling after it settles.
6. **Logs.** Streamed from the Container Apps log endpoint; if that is blocked (for example by a corporate proxy),
   acapilot falls back to `az containerapp logs show`, keeping TLS verification on.

### Code layout

```text
src/acapilot/
  cli.py          command-line options, entry point
  config.py       ~/.acapilot/config.toml and option precedence
  azure.py        Azure CLI credential, Resource Graph, ARM REST, logs, retries and throttling
  models.py       apps, revisions and status rules
  diagnose.py     rules that turn Azure data into findings, with confidence (no Azure calls)
  evidence.py     log windows, grouped errors, deployment correlation, in-memory session history
  compare.py      environment comparison: pairing, snapshots, masking, differences (no Azure calls)
  logs.py         timestamp normalisation and log styling
  updates.py      update check and Chocolatey upgrade hand-off
  terminal.py     shell hand-off and clipboard
  imagepin.py     is an image pinned? (:latest / no tag vs a version tag or digest)
  doctor.py       acapilot doctor checks, including install-folder permissions on Windows
  mock.py         offline sample data for --mock and tests
  viewstate.py    remembered list view (~/.acapilot/view-state.json)
  ui/             Textual screens: apps, detail, describe, diagnose, compare, logs, header/footer, dialogs
scripts/          install.ps1, packaging, release zip, version bump, install test, lock-deps.sh
requirements/     hash-locked build and security-tool dependencies (build.txt, tools.txt) and their .in sources
.github/workflows ci.yml, version-on-main.yml, release.yml
tests/            unit tests and offline UI tests
```

## Configuration

Create a starter file with `acapilot --write-config` (`~/.acapilot/config.toml`). Command-line options override it.

```toml
subscriptions = []                         # empty means all; set explicit names or IDs to narrow scope
env = "dev"                              # start filtered to matching environments
refresh = 30                             # seconds between list refreshes (minimum 10)
status_refresh = 300                     # seconds between revision re-reads for healthy apps
parallel = 4                             # concurrent Azure calls (maximum 32)
read_only = ["*prd*", "*prod*"]           # environments where restarts, shells and secrets are blocked
check_updates = true                     # look for a new version at startup
update_source = 'C:\packages\acapilot'   # single quotes keep the backslashes
ca_bundle = 'C:\certs\company-ca.pem'    # optional override; system certificate store is used by default
glyphs = "auto"                          # auto | unicode | safe (see below)
columns = ["status", "name", "replicas", "detail"]   # optional: which list columns to show
remember_view = true                     # restore filters, sort and selection at start (--fresh turns it off)
theme_preset = "default"                 # default | high-contrast | mono (NO_COLOR selects mono)
```

Other keys: `logs`, `exec`, `shell`, `show_secrets`, `theme`, `pipelines`.

The separate team policy can be provisioned by your organization; acapilot never writes or edits it. For example:

```toml
read_only = ["*prod*", "*uat*"]
require_prod_confirmation = true
allow_shell = false

[ai]
enabled = false
allow = ["*"]
deny = []

[mcp]
enabled = true
allow = ["approved-*"]
deny = ["*-experimental"]
```

Team read-only patterns and denials only add restrictions; personal config cannot re-enable a team-disabled shell
or make a team-protected environment writable. Production shell access always asks for confirmation; setting
`require_prod_confirmation = true` additionally asks before shells in non-production environments. AI/MCP allow/deny
rules are exposed for integrations to evaluate.
This is client-side defense in depth, not a replacement for Azure RBAC or Azure Policy. A local administrator can
change local files, and the audit log is not tamper-proof.

**Characters (`glyphs`):** Consolas and Lucida Console, the usual fonts in the Windows console and on Azure Virtual
Desktop, cannot draw the thin block characters used for charts, button edges and scroll bars; they show as boxes
with a question mark. With `glyphs = "safe"` acapilot draws only characters those fonts have (charts use `░▒▓█`,
rounded corners become square, `✔` becomes `√`). `auto`, the default, is safe on Windows and full Unicode
elsewhere. If your terminal font has them (Windows Terminal with Cascadia Mono), `glyphs = "unicode"` gives finer
charts.

**Colours:** every colour can be changed in a `[theme]` table, for example `ok = "#00ff7f"` or `background = "#0b0e14"`.
Keys: `label value key action scope alert ok border warn deploying stopped muted app system background surface
panel hover focus selection`.

**Logs (`logs`):** `auto` (default) tries the live REST stream, then the environment's Log Analytics workspace, then
the `az` CLI. `la` uses Log Analytics only: it uses acapilot's own HTTPS connection, so it works behind a proxy, but
lags by about 2-5 minutes (the source line says "Log Analytics, ~2-5 min delay") and needs the Log Analytics Reader
role on the workspace. A 409 `ErrorGeneratingAuthToken` from Azure is retried once, then the fallbacks continue.

**Pipeline names (`[pipelines]`):** CI/CD runs sign in as service principals. Map one to a readable name by its GUID
or first 8 characters; it is shown in Changes (`m`) and the preview instead of "pipeline (service principal 4b427351)".
The BY column still shows `CI`.

```toml
[pipelines]
4b427351 = "ADO billing release"
"4b427351-0000-4000-8000-00000000abcd" = "ADO billing release"
```

```text
acapilot [options]
  -e, --env TEXT              Start filtered to matching environments
  -s, --subscription VALUE    Limit subscriptions; repeatable
      --refresh SECONDS       Refresh interval, minimum 10
      --parallel N            Concurrent Azure calls (default 4, maximum 32)
      --logs auto|rest|la|az  Log source (la = Log Analytics only)
      --ca-bundle PATH        PEM CA bundle for enterprise/private TLS certificates
      --glyphs auto|unicode|safe  Characters for charts and borders (safe: Windows console fonts)
      --theme default|high-contrast|mono  Colour preset (NO_COLOR selects mono)
      --fresh                 Do not restore the remembered list view
      --exec auto|window|inline
      --shell COMMAND         Shell command for container exec
      --update-source SOURCE  Chocolatey source (name, URL or folder) to check for updates
      --no-update-check       Do not look for a newer version at startup
      --read-only             Block restarts, shells and secret values
      --config PATH           Use another config file
      --write-config          Create a starter config file
      --debug [PATH]          Write Azure call diagnostics
      --mock                  Offline sample data
      --doctor                Check the setup and exit (same as: acapilot doctor)
      audit --since 7d        Show recent local action-audit metadata
      fix-certs [--check]     Make the az CLI trust the CAs Windows trusts (verification stays on)
      export-ca [--output]    Export Windows' trusted CAs to a PEM file
      --login / --logout      Manage the Azure CLI session and exit
      --version               Print the version
```

**Certificate trust:** acapilot verifies HTTPS using the operating system's trusted certificate store by default.
On Windows this includes certificates deployed by AVD or company device policy. If the approved proxy CA is not
available to the app or Azure CLI, run `acapilot fix-certs`: it exports the certificates Windows trusts to
`~/.acapilot/ca-bundle.pem`, sets `ca_bundle` in your config and tests `https://management.azure.com/` with
verification on (`--check` only tests). To undo, delete the `ca_bundle` line. Then run `acapilot doctor` again. The configured bundle is passed to acapilot's `az` log fallback as well. You can also
point acapilot at an IT-provided PEM with `--ca-bundle`, `ca_bundle` or `ACAPILOT_CA_BUNDLE`
(`REQUESTS_CA_BUNDLE` also works). Never disable certificate verification; a self-signed certificate does not help,
because it is not the proxy's certificate.

**Deployment attribution:** the `BY` column shows a short name for who deployed each app:
up to four letters of the first name (`Alex`, `Sam`), with the surname initial when two people share it (`AleL`,
`AleK`). It reads the app's
`deployedBy` resource tag first. Apps without the tag are filled in gradually from the Azure activity log (one app
every few seconds, only for apps on screen, paused while Azure throttles): the newest successful update's caller.
Pipelines show `CI` and managed identities `MI`, because Azure records the pipeline's service principal, not the
person who started it; to show the person, let the pipeline set the tag, for example
`--tags deployedBy=$(Build.RequestedForEmail)` in Azure DevOps or `deployedBy=${{ github.actor }}` in GitHub Actions.
The list shows the short name only; the preview shows the full value and where it came from.

## Updating

When a newer version is available, the header shows `0.1.0  ↑ 0.1.1 · U`. Press `U` and confirm: acapilot closes,
and an administrator window waits for it to exit and runs `choco upgrade acapilot -y --version 0.1.1` against your
`update_source`. Start acapilot again afterwards. Pressing `U` with nothing pending checks now and tells you which
source it looked at and what it found.

| Installed with | How to upgrade |
|---|---|
| `install.ps1` (Chocolatey) | New `.nupkg` in the package folder, then `U`; or run `install.ps1` from the new zip |
| Portable | Run `install.ps1` from the new zip |
| Source / pip | `git pull` and `python -m pip install -e ".[dev]"`, or re-run the `pip install git+...` command |

**Coming from 0.9.x?** Versions restarted at 0.1.0 (see below), so `U` in a 0.9.x build does not offer 0.1.x.
Run `install.ps1` from the 0.1.0 zip once: it moves the old 0.9.x packages into `retired-0.9\` inside the package
folder (nothing is deleted) and installs 0.1.0. After that, `U` works as usual.

**Package feeds (optional).** Each release is also pushed to this repository's GitHub Packages NuGet feed. GitHub
Packages always needs a token to download NuGet packages, even for a public repository, so each person needs a
personal access token (classic) with only `read:packages`:

```powershell
choco source add -n acapilot-github -s "https://nuget.pkg.github.com/andetejas/index.json" -u <github-user> -p <token>
choco install acapilot -y --source acapilot-github
```

To push to your own internal feed on every release, set the repository secrets `INTERNAL_FEED_URL` and
`INTERNAL_FEED_API_KEY`. acapilot is deliberately **not** published to the public Chocolatey Community Repository or
nuget.org; the release workflow refuses those URLs.

## Versioning and releases

acapilot uses [semantic versioning](https://semver.org), starting at **0.1.0**:

| Pull request title | Next version |
|---|---|
| anything (default) | patch: `0.1.0` → `0.1.1` → `0.1.2` |
| contains `[minor]` | minor: `0.1.7` → `0.2.0` |
| contains `[major]` | major: `0.9.3` → `1.0.0` |

While the version starts with `0.`, the tool is in active development for the team; `1.0.0` marks the first stable
release. Only the pull request title counts: a marker in a commit description inside the pull request is ignored.
The earlier private builds 0.5–0.9.25 and the mistaken 1.0.0 are withdrawn and never offered as upgrades.

```mermaid
flowchart LR
    B["work on a branch"] --> PR["pull request<br/>CI: tests on Windows + Linux,<br/>package + install test"]
    PR --> M["merge to main"]
    M --> V["version-on-main<br/>bump version, move CHANGELOG<br/>notes, tag vX.Y.Z"]
    V --> R["release: build (read-only)<br/>tag on main? tests, exe, .nupkg, zip,<br/>SBOM, Chocolatey install test"]
    R --> P["release: publish (no repo code)<br/>sign provenance + SBOM attestation"]
    P --> GH["GitHub Release<br/>zip + .sha256 + SBOM"]
    P --> PKG["GitHub Packages<br/>(+ internal feed if set)"]
```

On every merge to `main`, the `version-on-main` workflow picks the next version (`scripts/next_version.py`), moves
the **Unreleased** notes in [CHANGELOG.md](CHANGELOG.md) under it, commits, tags `vX.Y.Z` and starts the `release`
workflow. Its **build** job checks the tag is on `main`, tests, builds the Windows executable from hash-locked
dependencies (`requirements/build.txt`), packages it, writes the SBOM and installs it with Chocolatey on a clean
Windows runner, all with a read-only token. Only then does the separate **publish** job, which runs no repository
code, sign build provenance, attach the SBOM and publish the release. The version job reads the title of the merge
that started it (not the newest commit on `main`), so two quick merges cannot mix up `[minor]`. Merging a Dependabot
update does not cut a release; its change ships with the next one. Every GitHub Action is pinned to a commit SHA.

## Daily maintenance

GitHub Dependabot checks Python dependencies and GitHub Actions every day at 09:00 IST. Compatible Python
minor/patch updates are grouped into reviewable pull requests; major updates remain separate. The CI workflow also
runs the supported Python and operating-system test matrix daily against `main`, in addition to running on pushes
and pull requests, and a nightly `pip-audit` scan of the locked dependencies (it never blocks pull requests).
After changing dependencies, run `scripts/lock-deps.sh` (needs `pip install uv`) and commit `requirements/*.txt`. Updates are not auto-merged: review the Dependabot pull request and passing CI before merging.

## Contributing

See the [contribution guide](CONTRIBUTING.md) for development setup, tests, packaging notes, and pull request
expectations. Bug reports and feature ideas can be submitted with the repository's issue forms.

## Troubleshooting

| Symptom | What to do |
|---|---|
| Anything not working | Run `acapilot doctor` first: it checks the whole setup and says what to fix |
| "Not signed in", "sign-in expired" or empty list | Press `L` or run `acapilot --login`, then check `az account list` shows the subscription |
| acapilot closed with "unexpected error" | Attach the crash log it names (in `~\.acapilot\crash\`) to an issue |
| "Azure is throttling requests" | Real HTTP 429 from Azure. acapilot slows down on its own; raise `status_refresh` or lower `parallel` if it persists |
| Logs fail with a certificate error | Check that the AVD trusts its corporate proxy CA, then run `acapilot --doctor`. If it is not deployed to the OS trust store, ask IT to install it or configure an approved PEM file with `ca_bundle`; certificate checks stay enabled. |
| Boxes with `?` in charts, buttons or scroll bars | The terminal font lacks those characters. Set `glyphs = "safe"` (the default on Windows), or use Windows Terminal with Cascadia Mono |
| `U` says no package was found | Check `update_source` points at the folder with the new `.nupkg`; `U` tells you which source it checked |
| `U` does nothing on a 0.9.x build | Run `install.ps1` from the 0.1.0 zip once (see [Updating](#updating)) |
| Something else | Run `acapilot --debug` and attach the log to an [issue](https://github.com/andetejas/acapilot/issues) — it has no secrets, but check before posting |

## Permissions and safety

Browsing, status, describe, diagnosis and logs need **Reader** on the subscriptions or resource groups. Actions need
more: `Microsoft.App/containerApps/revisions/restart/action` to restart, `Microsoft.App/containerApps/containers/exec/action`
for a shell, and permission to list secrets to see secret values. Azure RBAC is always the source of truth.

Environments whose names contain `prd`, `prod` or `production` are read-only by default, every action asks for
confirmation, and secret values stay masked until you reveal one (`show_secrets = false` turns revealing off).

See [SECURITY.md](SECURITY.md) for what acapilot stores on disk, what it masks, how releases are built and verified,
how install folders are locked on shared machines, and how to report a vulnerability.

## License

MIT — see [LICENSE](LICENSE). Bundled third-party components keep their own licences: see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Community files: [Code of Conduct](CODE_OF_CONDUCT.md),
[Governance](GOVERNANCE.md), [Support](SUPPORT.md).
