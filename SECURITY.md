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
| `~/.acapilot/audit.jsonl` | Local record of restarts, start/stop, shell, environment edits and secret reveals: time, resource, action, field names, outcome. Rotated at 5 MB, three older files kept | No values, arguments or tokens |
| `~/.acapilot/team-policy.toml` | Optional team restrictions (read-only environments, shell, AI) | No |
| `~/.acapilot/debug.log` | Only with `--debug`: Azure calls (method, URL without query string, status, time) | No tokens or bodies |
| `~/.acapilot/ca-bundle.pem` | Only after `acapilot export-ca`: public CA certificates | No (certificates are public) |
| `./acapilot-logs/*.log` | Only when you press `s` in the log screen: the log lines on screen | **Not masked.** Your application's own output is saved as it is |

**The team policy and the audit log are guardrails, not enforcement.** They sit in your own profile, so anyone who can
sign in as you can edit or delete them. They prevent honest mistakes and leave a trail; they do not stop a determined
user. A broken or missing policy fails closed: restarts, start/stop, shell and environment edits are refused and secret
values stay hidden. Azure RBAC and Azure Policy remain the real access control.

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

How a release is built, and how you can check that the file you downloaded is the one GitHub built:

- **Built from main only.** A release is built from a `vX.Y.Z` tag, and the release workflow refuses a tag that is
  not on `main` or whose version does not match the code.
- **Build and publish are separate jobs.** The build job (tests, `acapilot.exe`, the Chocolatey package, the zip,
  the SBOM) runs with a **read-only** token and does not keep git credentials. The publish job, which holds the
  write token, runs **no repository code**: it only signs, uploads and publishes the files the build job made.
- **Pinned and locked.** Every GitHub Action is pinned to a full commit SHA. Everything that goes into the
  executable is installed from `requirements/build.txt`, where each package has a SHA-256 hash; pip refuses any
  file that does not match. Regenerate with `scripts/lock-deps.sh`.
- **Signed provenance.** `acapilot.exe`, the zip and the `.nupkg` carry a GitHub build-provenance attestation
  (Sigstore, keyless) when the repository is public. It proves which workflow, commit and repository built them:

  ```powershell
  gh attestation verify .\acapilot-X.Y.Z-windows.zip -R andetejas/acapilot
  gh attestation verify "$env:ProgramData\acapilot\acapilot.exe" -R andetejas/acapilot
  ```

  Every release also has a `.sha256` checksum (`Get-FileHash .\acapilot-X.Y.Z-windows.zip`).
- **SBOM.** `acapilot-X.Y.Z-sbom.cdx.json` (CycloneDX) lists every Python package inside the executable with its
  version and licence, and is attested against the same files.
- **Vulnerability scan.** A nightly CI job runs `pip-audit` on the locked dependencies. It does not block pull
  requests; a red nightly run means a dependency needs a bump.
- The executable is **not Authenticode code-signed yet**, so Windows SmartScreen may warn about an unknown
  publisher. Provenance above is the way to verify it until then.
- Dependencies and GitHub Actions are kept current by Dependabot; CI runs daily. Merging a Dependabot update does
  not cut a release on its own.

## Install folders (shared machines)

On a shared machine such as an Azure Virtual Desktop host, anything a standard user can write to and an
administrator later runs is a way to gain administrator rights. acapilot's installers therefore lock their folders:

| Folder | Who can change it | Why |
|---|---|---|
| `C:\ProgramData\acapilot` (Chocolatey install, on the machine `PATH`) | Administrators and SYSTEM; Users read and run only | New folders under ProgramData let any user add files; a planted DLL or exe would run as whoever starts acapilot |
| The package folder chosen in `install.ps1` (default `C:\packages\acapilot`, a priority-1 Chocolatey source) | Administrators and SYSTEM; Users read only | A planted `acapilot.X.Y.Z.nupkg` would be installed by the next administrator who upgrades |
| `%LOCALAPPDATA%\Programs\acapilot` (portable install) | That user only | Per-user, already private |

`install.ps1` applies this with `icacls` (by SID, so it works in every Windows language); pass
`-KeepFolderPermissions` to leave an existing folder as it is. For a **network share**, ask the share owner to allow
write access to administrators only. `acapilot doctor` checks both folders and warns when Everyone, Users,
Authenticated Users or Domain Users can write to them.

Inside acapilot, the app list marks images that use `:latest` or no tag with `!` and `:unpinned` lists them: such an
app can run different code after a restart or scale-out without anyone deploying.
