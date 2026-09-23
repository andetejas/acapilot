# acapilot

Production-oriented terminal UI for Azure Container Apps. Browse applications
across subscriptions, resource groups, and environments; inspect revisions and
replicas; stream logs; describe configuration; and open a shell without
switching to the Azure portal.

[![CI](https://github.com/andetejas/acapilot/actions/workflows/ci.yml/badge.svg)](https://github.com/andetejas/acapilot/actions/workflows/ci.yml)
[![Release](https://github.com/andetejas/acapilot/actions/workflows/release.yml/badge.svg)](https://github.com/andetejas/acapilot/actions/workflows/release.yml)
[![Latest release](https://img.shields.io/github/v/release/andetejas/acapilot)](https://github.com/andetejas/acapilot/releases/latest)

## Requirements

- Python 3.10 or newer for local installation
- Azure CLI for real Azure usage
- An Azure identity with access to the subscriptions and resource groups you want to inspect
- Windows Terminal on Windows; PowerShell, Command Prompt, or a modern terminal on other platforms

## Install on Windows

Each release has one download: `acapilot-X.Y.Z-windows.zip`, with a
`.sha256` checksum next to it. The zip holds the Chocolatey package
(`acapilot.X.Y.Z.nupkg`, which contains `acapilot.exe`), `install.ps1` and
`INSTALL.txt`.

1. Download the zip from the [latest release](https://github.com/andetejas/acapilot/releases/latest)
   and extract it (right-click → **Extract All**).
2. In the extracted folder, run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

3. When asked **Where should acapilot packages be stored?**, press Enter for
   `C:\packages\acapilot`, or type another folder. A shared folder such as
   `\\fileserver\tools\acapilot` lets a whole team upgrade from one place.
   Approve the administrator (UAC) prompt.

The installer copies the package into that folder, registers the folder as
the Chocolatey source `acapilot-local`, installs acapilot into
`C:\ProgramData\acapilot` (on the machine `PATH`), and writes
`update_source` to `~\.acapilot\config.toml` so `U` checks the same folder.
Unattended: `.\install.ps1 -PackageDir \\fileserver\tools\acapilot -Yes`.

Without Chocolatey, the installer offers a portable install into
`%LOCALAPPDATA%\Programs\acapilot` (on your user `PATH`). Portable copies are
upgraded by running `install.ps1` from the next release zip.

Then check Azure CLI, sign in, and start:

```powershell
az --version
acapilot --login
acapilot
```

The executable may trigger a SmartScreen “Unknown publisher” warning until it
has an organization code signature. Verify the download against the `.sha256`
file (`Get-FileHash .\acapilot-X.Y.Z-windows.zip`) before running it.

Uninstall with `choco uninstall acapilot -y`: it removes the executable and the
PATH entry, but keeps your Azure CLI login and `~\.acapilot\config.toml`.

## Run locally from a clone

Use this workflow when developing or testing acapilot:

### Windows PowerShell

```powershell
git clone https://github.com/andetejas/acapilot.git
cd acapilot
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m acapilot --mock
```

### macOS, Linux, WSL, or Git Bash

```bash
git clone https://github.com/andetejas/acapilot.git
cd acapilot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m acapilot --mock
```

`--mock` is offline and safe: it uses deterministic sample subscriptions,
resource groups, apps, replicas, and logs. It does not call Azure or open a
real shell.

Run the tests and start the real app from the activated environment:

```bash
python -m pytest -q
acapilot --login
acapilot
```

The editable install reads the checked-out source directly; rebuilding the
Windows executable is not required for normal development.

## Authentication

acapilot uses the shared Azure CLI session provided by `az login`. It does not
store Azure passwords, client secrets, or access tokens.

```bash
acapilot --login     # run the interactive Azure CLI login flow, then exit
acapilot             # start the TUI with the current Azure CLI session
acapilot --logout    # sign out of the shared Azure CLI session, then exit
```

The TUI also provides:

- `L` — run `az login` interactively and reload Azure data
- `K` — run `az logout` and close acapilot

Startup reports whether it is using a cached Azure CLI session. Logout is not
automatic because the session is shared with other Azure tools.

## TUI workflow

The application opens on the **Apps** screen.

1. Press `g` to load and choose a subscription. Type in the search box to
   narrow a large subscription list.
2. Press `/` to filter visible apps, or `:` and enter `sub <name>` to switch
   subscriptions directly from the command bar.
3. Press `e` to cycle environments, or `1`–`9` to jump to an environment.
4. Select an app with the arrow keys.
5. Press `Enter` to inspect revisions and replicas, or `w` to see why an app is failing.
6. Press `d` to describe the selected app or revision.
7. Press `l` to stream logs from a running replica.
8. Press `x` for a shell in a new terminal tab, or `X` for a shell here.
9. Press `o` for the Azure portal or `u` for the public app URL.
10. Press `?` for in-app help and `q` to quit.

### Apps screen

The screen is laid out to keep the list as large as possible: a 4-line header,
a search box with filter pills (**Status**, **Type**, **Region**) above the
list, a preview panel for the selected app below it, and the key hints on one
line at the bottom (`?` lists every key).

- Each status has its own symbol and colour: ● UP, ○ IDLE, ◌ DEPLOYING,
  ▲ REV-FAIL, ◆ UNHEALTHY, ■ STOPPED, ✖ FAILED, ? UNKNOWN.
- **TAG** shows the image tag (`1.0.109849`); the full image is in the preview.
- **DEPLOYED** reads `1d ago · 22 Sep 11:14` (time in IST).
- The ENVIRONMENT column is hidden while one environment is selected.
- **Type** is the environment type (Express, Workload profiles or Consumption
  only), read from the app's managed environment.
- The preview shows the environment, region, URL, active revisions with traffic
  and replicas, when it was deployed, and the top finding from **Why is it
  failing?** worked out from data already loaded (no extra Azure calls).

| Key | Action |
|---|---|
| `g` | Search and switch subscription |
| `e` | Cycle environments |
| `1`–`9`, `0` | Select an environment or all environments |
| `/` | Search by app, environment, status, image or region |
| `f` | Filters: status, environment type, region (`F` clears search and filters) |
| `p` | Show only problems (not UP, IDLE or DEPLOYING) |
| `v` | Show or hide the preview panel |
| `Enter` | Open app details |
| `w` | Why is it failing? (diagnosis) |
| `d` | Describe |
| `l` | Logs |
| `x`, `X` | Shell in a new terminal or this terminal |
| `L`, `K` | Login or logout |
| `U` | Check for a new version, or install the one that was found |
| `r` | Refresh now: re-read every app's revisions |
| `?` | Help |
| `q` | Quit |

### Why is it failing? (`w`)

Press `w` on any app, in the apps list or the app screen, for a plain-language
diagnosis. acapilot reads the app configuration, its revisions (including a
newest revision that never became ready), replica and container state, the
recent Azure system events, and the error lines from the most suspicious
container's output. It then groups what it found into findings, most severe
first. Each finding shows the evidence it is based on and what to try next.

It recognises, among others: images that cannot be pulled (naming the
registry and its pull identity), containers running out of memory (showing
the current memory), secrets that cannot be read from Key Vault, apps not
listening on the ingress target port, failing health probes, crash loops and
restart counts, missing capacity or quota, and a health probe that checks a
different port than ingress. A line in the app's own output alone is reported
as a warning; it becomes critical only when Azure's state or events confirm it.

On the diagnosis screen, `l` opens the logs of the container behind the top
finding, `y` copies the whole report for a ticket or chat, and `r` checks
again. The diagnosis only reads data; it is allowed in read-only
environments and never shows secret values.

### Details and logs

In app details, `w` explains a failure, `a` shows inactive revisions, `R` restarts a revision after
confirmation, and `Esc` returns to the previous screen.

In the log screen:

| Key | Action |
|---|---|
| Mouse drag + `Ctrl+C` | Select and copy log text |
| `y` | Copy visible log lines |
| `s` | Save visible lines to `./acapilot-logs/` |
| `m` | Insert a visual marker while tailing |
| `a` | Cycle app output + system events / app only / system only |
| `e` | Toggle errors-only view |
| `w` | Toggle wrapped view |
| `f` | Pause or resume following |
| `c` | Clear the displayed history |
| `Esc` | Stop the stream and return |

The log screen streams the container's output and Azure's system events for the
app together. Every line starts with its source, **App** or **System**, and its
stream: **OUT** (stdout), **ERR** (stderr) or **STS** (status and platform
events), like the Container Apps portal. Copied and saved lines keep these tags.

Log timestamps are normalized to `YYYY-MM-DD HH:MM:SS`. The REST log endpoint
is attempted first; if Azure or the local certificate trust chain rejects it,
acapilot keeps TLS verification enabled and falls back to
`az containerapp logs show`.

### Enterprise certificate / proxy setup

Do not disable certificate verification. If your corporate proxy or private
Azure network uses an internal CA, export its PEM certificate bundle and point
acapilot at it:

```powershell
$env:ACAPILOT_CA_BUNDLE = "C:\certs\company-ca.pem"
acapilot
```

The equivalent command-line and config-file settings are:

```powershell
acapilot --ca-bundle "C:\certs\company-ca.pem"
```

```toml
ca_bundle = "C:\\certs\\company-ca.pem"
```

`REQUESTS_CA_BUNDLE` and `CURL_CA_BUNDLE` are also honored by the underlying
HTTP client. If no trusted bundle is configured, acapilot reports the TLS
failure and safely falls back to the Azure CLI log stream.

## Command-line options

```text
acapilot [options]
  -e, --env TEXT              Start filtered to matching environments
  -s, --subscription VALUE    Limit subscriptions; repeatable
      --refresh SECONDS       Refresh interval, minimum 10
      --parallel N            Concurrent Azure calls (default 4, maximum 32)
      --logs auto|rest|az     Select log source
      --ca-bundle PATH        PEM CA bundle for enterprise/private TLS certificates
      --exec auto|window|inline
      --shell COMMAND         Shell command for container exec
      --update-source SOURCE  Chocolatey source (name or URL) of the internal feed to check
      --no-update-check       Do not look for a newer version at startup
      --read-only             Block restarts, shells, and secret values
      --config PATH           Use a config file instead of ~/.acapilot/config.toml
      --write-config          Create a starter config file
      --debug [PATH]          Write Azure call diagnostics
      --mock                  Use offline sample data
      --login / --logout      Manage the Azure CLI session and exit
      --version               Print the version
```

Generate and edit a configuration file:

```bash
acapilot --write-config
```

The list refreshes every `refresh` seconds from one Resource Graph query. To stay
clear of Azure throttling (HTTP 429), an app's revisions are read again only when
the list shows a change, every minute for apps with a problem, and every
`status_refresh` seconds (default 300) for healthy apps, spread over time. When
Azure throttles anyway, acapilot runs fewer calls in parallel, keeps showing the
last known status (marked in the NOTE column) and says so in the status bar.

The file supports `env`, `subscriptions`, `refresh`, `status_refresh`, `parallel`, `logs`,
`ca_bundle`, `exec`, `shell`, `read_only`, `show_secrets`, `check_updates`,
`update_source`, and `theme`.
Command-line options override file values. Production-like environments
(`prd`, `prod`, and `production`) are read-only by default.

## Architecture

```text
CLI (src/acapilot/cli.py)
  ├─ config.py       TOML configuration and CLI precedence
  ├─ azure.py        Azure CLI credential, ARM, Resource Graph, logs, retries
  ├─ models.py       App and revision data models/status calculations
  ├─ mock.py         Offline Azure implementation for development/tests
  ├─ diagnose.py     Rules that turn Azure data into findings (pure, no Azure calls)
  ├─ logs.py         Timestamp normalization and log-level styling
  ├─ terminal.py     Shell handoff and clipboard integration
  ├─ updates.py      Internal-feed update check and Chocolatey upgrade hand-off
  └─ ui/
      ├─ app.py      Textual application, auth, context refresh, safety
      ├─ apps.py     Subscription/resource-group/environment app list
      ├─ detail.py   Revisions and replicas
      ├─ describe.py Configuration tabs and secret masking
      ├─ diagnose.py Why-is-it-failing screen and data collection
      ├─ logs.py     Streaming, filtering, marking, copy/save
      ├─ chrome.py   Header, hints, frames, breadcrumbs
      └─ modals.py   Help, confirmation, and context selection
```

Supporting files:

- `pyproject.toml` — package metadata, dependencies, test and lint settings.
- `entry_point.py` and `acapilot.spec` — PyInstaller executable build.
- `scripts/package-nuget.ps1` and `acapilot.nuspec` — NuGet/Chocolatey package.
- `scripts/package-release.ps1` — the release zip and checksum.
- `scripts/install.ps1` — installer shipped in the zip (asks for the package folder).
- `scripts/test-install.ps1` — installs the zip with Chocolatey in CI and checks it.
- `chocolateyinstall.ps1` and `chocolateyuninstall.ps1` — Chocolatey install and cleanup.
- `.github/workflows/ci.yml` — matrix tests and lint.
- `.github/workflows/release.yml` — Windows executable and NuGet release.
- `.github/workflows/version-on-main.yml` — patch version, changelog update, tag, and release dispatch.
- `tests/` — unit tests and Textual mock-data smoke tests.
- `scripts/aca-status.sh` — stand-alone bash + jq status report, no Python needed.
- `tools/rename.py` — rebrand the project under a new name (developer tool, not packaged).

## Permissions

For read-only browsing, logs, descriptions, and status:

- Reader on the subscriptions or resource groups
- Appropriate access to Container Apps resources

Additional actions require:

- `Microsoft.App/containerApps/revisions/restart/action` for restart
- `Microsoft.App/containerApps/containers/exec/action` for shell access
- Permission to list secrets for secret inspection

Azure RBAC remains the source of truth. acapilot does not bypass it.

## Releases

Merges to `main` automatically:

1. Move the current `Unreleased` notes under the next patch version and reset `Unreleased`.
2. Increment the patch version.
3. Create an annotated `vX.Y.Z` tag.
4. Build and test the Windows executable, and check its `--version`.
5. Build `acapilot.X.Y.Z.nupkg` and the release zip with `install.ps1`.
6. Install the zip on the Windows build agent with Chocolatey and check the
   installed version (the same test runs on every pull request).
7. Publish `acapilot-X.Y.Z-windows.zip` and its `.sha256`, and push the
   package to your internal feed when that is configured.

See [GitHub Releases](https://github.com/andetejas/acapilot/releases) for
downloads and [CHANGELOG.md](CHANGELOG.md) for user-facing changes.

### Update notifications (internal Chocolatey feed)

When acapilot was installed from your internal Chocolatey feed, it can tell you
that a newer version is published and upgrade for you:

1. At startup, in the background, acapilot runs `choco search acapilot --exact`.
   Chocolatey already holds the feed address and your credentials, so acapilot
   never handles feed passwords or downloads files itself.
2. If the feed has a newer version, a notification appears and the header's
   **Version** line shows `0.9.17  ↑ 0.9.18 · U`.
3. Press `U`. After you confirm, acapilot closes and an administrator window
   (Windows UAC prompt) waits for it to exit, then runs
   `choco upgrade acapilot -y`. Start acapilot again afterwards. The window is
   separate because Windows cannot replace an executable that is still running.
4. Press `U` at any time with no update pending to check on demand.

Settings, all optional:

```toml
check_updates = true                # set false to turn the startup check off
update_source = "internal-feed"     # Chocolatey source name, feed URL, or package folder
```

**Package folder:** `install.ps1` sets this up for you. To upgrade later, put
the new `acapilot.X.Y.Z.nupkg` (from the release zip) into the package folder
and press `U`, or run `install.ps1` from the new zip. If `U` finds no package
and no folder is configured, acapilot asks where the packages are kept and
saves your answer as `update_source`. To set it by hand, use single quotes so
the backslashes are kept:

```toml
update_source = 'C:\packages\acapilot'
```

Pressing `U` with no update pending tells you which source it checked and the
newest version it found there, so you can see at once whether the new package
is missing from the folder.

**Distribution is internal only.** acapilot is not published to the public
Chocolatey Community Repository or nuget.org, and the release workflow refuses
to push to either. Share it through a package folder (a network share works
well for a team) or an internal NuGet/Chocolatey feed.

**GitHub Packages (private feed, no extra server):** every release also
publishes the package to this repository's GitHub Packages feed, which stays
private because the repository is private. Each developer sets it up once, in
an administrator PowerShell, with a GitHub personal access token (classic) that
has only the `read:packages` scope:

```powershell
choco source add -n acapilot-github -s "https://nuget.pkg.github.com/andetejas/index.json" -u <github-user> -p <token>
choco install acapilot -y --source acapilot-github
```

Chocolatey stores the token encrypted. Leave `update_source` empty (or set it
to `'acapilot-github'`) and `U` finds new releases there. Do not use
`dotnet nuget add source ... --store-password-in-clear-text` for this: it
configures the .NET tools, not Chocolatey, and writes the token as plain text.
Chocolatey's support for v3-only feeds such as GitHub Packages is checked by
the release workflow on every release (see the run summary); if that check
reports a problem, use a package folder or another internal feed instead.

**Publishing to an internal feed automatically:** the release workflow pushes
the `.nupkg` to your feed when the repository secrets `INTERNAL_FEED_URL`
(the feed's NuGet push URL) and `INTERNAL_FEED_API_KEY` are set. Without them
that step is skipped.

`--no-update-check` and `--update-source` do the same from the command line.
The check needs the `choco` command on `PATH` and does nothing without it.
Copies that were not installed by Chocolatey (a source checkout or a portable
install) do not upgrade themselves; `U` copies the upgrade command to the
clipboard instead. A failed check is silent at startup and never blocks the app.

### Upgrading on Windows

- **Installed with install.ps1 (Chocolatey):** put the new `.nupkg` in the
  package folder and press `U` when acapilot reports the new version, or run
  `install.ps1` from the new release zip. Chocolatey replaces the
  installed executable and preserves your Azure CLI login and
  `~\.acapilot\config.toml`.
- **Portable install:** close acapilot and run `install.ps1` from the new
  release zip.
- **Local source checkout:** activate the existing virtual environment and
  run `git pull`, then `python -m pip install -e ".[dev]"`. No executable
  rebuild is needed.

### Release documentation checklist

For every versioned release:

- [x] The `version-on-main` workflow automatically moves `Unreleased` notes under the generated version.
- [ ] Review the generated user-visible entry in `CHANGELOG.md` after the release.
- [ ] Keep `README.md` commands, shortcuts, package names, and artifact names
      aligned with the current source and workflow.
- [ ] Check every README workflow/path link against the repository.
- [ ] Verify `acapilot --version` matches the tag.
- [ ] Verify the release contains `acapilot-X.Y.Z-windows.zip` and its
      `.sha256`, and that the install smoke test passed.
- [ ] Confirm the release notes link to the changelog and contain no PR-only
      implementation summary.

## License

MIT. See [LICENSE](LICENSE).
