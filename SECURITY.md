# Security

acapilot is a local, read-mostly terminal tool for Azure Container Apps. This page says what it does with your
credentials and data, where its limits are, and how to report a problem.

## Reporting a vulnerability

Please do **not** open a public issue. Use GitHub's private reporting instead:
**Security → Report a vulnerability** on <https://github.com/andetejas/acapilot/security>. Include the acapilot
version (`acapilot --version`), what you did, and what you expected. Remove tokens, keys and company data from logs
before attaching them. You will get an answer within a few working days.

Only the newest release receives fixes. Upgrade with `U` in acapilot or `install.ps1` from the latest release zip.

## Credentials

- acapilot signs in through the **Azure CLI** (`az login`). It never asks for, stores or logs a password, client
  secret or certificate.
- Access tokens come from `az` (`AzureCliCredential`) and are kept **in memory only** for the running session.
- Everything you can see or do is decided by **Azure RBAC**. acapilot cannot do more than your account can.
- Environments whose names match `read_only` (by default `*prd*`, `*prod*`, `*production*`) block restarts, start/stop, environment variable edits, shells
  and secret values. Every write action asks for confirmation first.

## Network

- Only HTTPS to Azure (`management.azure.com`, the Container Apps log endpoints) and, for updates, your Chocolatey
  source. **No telemetry** is sent anywhere.
- Certificates are always verified. acapilot trusts the operating system's certificate store (so company proxies
  that Windows trusts work), plus an optional `ca_bundle`. There is no option to turn verification off; do not
  use `AZURE_CLI_DISABLE_CONNECTION_VERIFICATION` either.

## Files acapilot writes

| File | Contents | Secrets? |
|---|---|---|
| `~/.acapilot/config.toml` | Your settings | No (never put keys or passwords in it) |
| `~/.acapilot/apps-cache.json` | App inventory for a fast start: names, environments, images, status, the `deployedBy` tag | No secret values, no app configuration. It can contain the e-mail address in `deployedBy` |
| `~/.acapilot/view-state.json` | The last view: environment, status filter, sort, preview and wrap switches, selected app id | No: filters and app ids only. Written with owner-only permissions (0600). Turn off with `remember_view = false` or `--fresh` |
| `~/.acapilot/crash/crash-*.log` | Traceback after an unexpected error (last 10 kept) | Masked: no local variables; tokens, keys and passwords removed (see below) |
| `~/.acapilot/debug.log` | Only with `--debug`: Azure calls (method, URL without query string, status, time) | No tokens or bodies |
| `~/.acapilot/ca-bundle.pem` | Only after `acapilot export-ca`: public CA certificates | No (certificates are public) |
| `./acapilot-logs/*.log` | Only when you press `s` in the log screen: the log lines on screen | **Not masked.** Your application's own output is saved as it is |

On Windows the files live in your user profile, which by default only you (and administrators) can read; acapilot
also restricts the inventory cache to its owner on Linux and macOS.

## Masking and its limits

Secret values are masked in crash logs, `acapilot doctor` output, the **Why is it failing?** screen and its copied
report (`y`), and the environment comparison; in the log screen only `Y` (markdown for a chat) is masked, while `y` and `s`
copy and save your application's lines as they are.
One shared rule set (`src/acapilot/masking.py`) decides what looks secret:

- names such as `PASSWORD`, `SECRET`, `TOKEN`, `API_KEY`, `ACCESS_KEY`, `CONNECTION_STRING`, `SAS`, `CREDENTIAL`;
- values such as `Bearer …`, JWTs (`eyJ…`), `AccountKey=…`, `SharedAccessKey=…`, `sig=…`, `Password=…`,
  private key blocks and long base64 strings.

These are **patterns, not proof**. A secret with an unusual name *and* an unusual shape can slip through. Check
crash logs and reports before sharing them outside your team. Values that look secret in the environment
comparison are never shown; they are compared by a short fingerprint only. Secret values in **Describe → Secrets**
are hidden until you reveal them, and revealing is blocked in read-only environments.

## Supply chain

- Releases are built by GitHub Actions from the tagged commit, smoke-tested with a real Chocolatey install, and
  published with a `.sha256` checksum. Verify with `Get-FileHash .\acapilot-X.Y.Z-windows.zip`.
- The executable is **not code-signed yet**, so Windows SmartScreen may warn about an unknown publisher.
- Dependencies and GitHub Actions are kept current by Dependabot; CI runs daily.
