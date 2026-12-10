# Changelog

acapilot follows [semantic versioning](https://semver.org): `MAJOR.MINOR.PATCH`. Every merge to `main` releases the
next patch version (0.1.0, 0.1.1, 0.1.2, ...). Put `[minor]` or `[major]` in the pull request title for a bigger step.
Write your notes under **Unreleased**; the release workflow moves them under the new version number.

## Unreleased

## 0.1.41

- **Fix: the screen froze for a few seconds and the arrow keys stuck (Windows).** The stall reports showed the cause.
  Textual sleeps for each timer in the shared thread pool (12 threads on an 8-core laptop), and acapilot's Azure
  reads used the same pool. With around 100 apps, reads waiting for Azure filled the pool, so the timers that redraw
  the screen and handle key repeat could not run. Timers and reads now have separate pools, so waiting reads can no
  longer freeze the screen.
- **Less piling up:** an older status pass stops reading as soon as a newer one starts (for example after switching
  environment), and only one metrics read and one deployer read wait for Azure at a time.

## 0.1.40

- **Hang report:** when the screen stops responding for more than 3 seconds, acapilot writes `stall-<time>.log` in
  `~/.acapilot/crash` with where acapilot was stuck (stack frames only), the last Azure calls (names and ids
  removed) and a few counts, samples again after 10 seconds if the hang continues, and tells you the file name when
  the screen recovers. It never records logs or data from your container apps. `ACAPILOT_NO_WATCHDOG=1` turns it off
  and `ACAPILOT_STALL_SECONDS` changes the 3 seconds.

- **Apps list uses the width of your terminal:** the TAG and APP columns now widen to show their whole value (the
  version at the end of a tag was being cut off) whenever there is room, and NOTE keeps what is left. A tag is also
  shortened to just the version when the image repository matches the app name in any letter case. The README now
  explains what the NOTE column shows.

## 0.1.39

- **Change the theme from inside the app:** press `ctrl+t` (or type `:theme nord`) to pick a theme from a list that
  shows each theme's colours. The choice is saved to the config file (`theme_preset`) and the screen redraws with it;
  the Azure sign-in and your remembered filters and selection are kept. `--theme` on the command line still wins on
  the next start.

- **More themes:** `nord`, `dracula`, `gruvbox` and `solarized` (all dark) join `default`, `high-contrast` and `mono`.
  Choose one with `--theme NAME` or `theme_preset` in the config file; `[theme]` overrides still apply on top. A test
  checks that text is readable (at least 4.5:1) on every preset. Fonts are the terminal's own setting; the README says
  which ones look best.

## 0.1.38

- **Hand-off: evidence bundle and postmortem draft.** Press `B` on an app (Apps list or app screen) to copy an
  evidence bundle: state now, the last revisions, what changed with the ranked suspects, recent changes from the
  activity log, last-hour metrics, findings and the recent system log. It is read-only, secrets are masked, and it lists
  anything it could not read. `acapilot report APP` writes a postmortem draft from the same facts, with TODO blanks for
  what only a person can write (summary, impact, cause, follow-ups); `--evidence` writes the bundle instead, `-e ENV`
  picks one app when several share a name, and `--out FILE` saves it (it never overwrites a file).

## 0.1.37

- **Suspect ranking in What changed?:** press `t` on the revision diff to rank the differences, most suspicious first,
  with the reasons next to each one (new image, removed variable, address of another service, less memory, a changed
  probe, scale to zero, an image with no fixed tag). The top suspect also shows on the info panel and the copied report
  starts with "Where to look first". The score is a guide for where to look, not a verdict.

## 0.1.36

- **Help (`?`) is complete again:** the app screen now lists `m` (metrics and who changed the app), `o` (open in the
  Azure portal) and `u` (open the app URL), and the apps list lists `D` and `:diff`. A new test fails when a visible key
  is missing from its screen's help.
- README: environment variables are documented in one table.

## 0.1.35

- **What changed? (`D` or `:diff app`):** compares two revisions of an app on image, resources, scale, environment
  variables and probes. The default is the newest revision against the last healthy one (or the one before it when the
  newest is healthy). On the app screen, `D` on a revision row compares it with the revision created before it. `a`
  shows every item, `s` swaps sides, `[` and `]` pick an older or newer comparison, `y` copies a report. Secret values
  stay masked. The Metrics hint on the app screen moved to the help (`?`) to keep the footer at six hints.

## 0.1.34

- **doctor:** an unreachable update folder is now a warning, not a failure, so `acapilot doctor` no longer exits with
  1 for it (acapilot works without its update feed). `--live` reads 30 days of activity instead of 7 and says
  "nothing to compare" when Azure answers with an empty list, instead of showing a passed check.

## 0.1.33

- Automated release from merged main changes.

## 0.1.32

- **`acapilot doctor --live`:** reads one real app with GET requests only and reports fields Azure sends as `null` and
  where the demo data differs from real answers. `--app NAME` picks the app, `--shapes FILE` saves field names and
  types (no values) for a bug report. New page `docs/verified.md` lists what has been tried on real Azure and how to
  check your own apps.
- **The demo can answer like Azure:** `ACAPILOT_MOCK_NULLS=1` makes `--mock` send empty values as `null`. A new test
  opens every screen with those answers (this is how the empty replicas table of 0.1.31 would have been caught).
- **CI names the failed tests:** a failed test run lists each failed test and its first error line in the run summary.

## 0.1.31

- **Replicas now show on real Azure apps:** the app screen stayed on "reading active replicas..." with an empty table
  when Azure answered `"initContainers": null` (the offline demo always sent an empty list). The table now fills, and
  if anything on the screen still fails it says so ("could not show replicas: ...") instead of waiting forever.

## 0.1.30

- **Secret values stay hidden when the team policy is broken:** a configured but invalid or unreadable policy already
  blocked changes; it now also blocks revealing secret values.
- **The audit log rotates:** at 5 MB `audit.jsonl` becomes `audit.jsonl.1` (then `.2`, `.3`; older files are deleted).
  `acapilot audit` and `:audit` read all of them.
- **Clearer limits:** the README and SECURITY.md say plainly that the team policy and audit log are guardrails, not
  enforcement. The roadmap now shows what shipped and what is next.

## 0.1.29

- **Releases survive a failed tag push:** the version job retries the tag push, and running it again after a lost
  tag creates the missing tag and starts the release (0.1.28 lost its tag once).

## 0.1.28

- Added an opt-in AI explanation for deterministic diagnosis evidence, with Ollama and Groq behind one provider
  interface. AI is disabled by default, asks before sending evidence, and never takes actions. The README lists every
  AI setting (provider, Ollama URL and model, Groq model and `GROQ_API_KEY`) and what is sent. A team policy `[ai]`
  block now really blocks the `A` key.

## 0.1.27

- **Start a release by hand:** `Version and release` can be run from the Actions tab (branch `main`), for the rare
  merge that did not start one. It does nothing when the tip of `main` is already a release commit.

- README badges for CodeQL and the OpenSSF Scorecard.
- **Governance foundation:** an optional team policy file (`~/.acapilot/team-policy.toml`, `team_policy` in config or
  `ACAPILOT_POLICY`) that only adds restrictions: team read-only environments, shells off, extra confirmation in
  production, and AI/MCP allow and deny lists for later features. An invalid policy turns writes off and keeps browsing.
  A local action audit (`~/.acapilot/audit.jsonl`, `acapilot audit --since 7d`, `:audit`) records time, actor, action,
  changed field names, policy decision and outcome, never values or tokens. `acapilot doctor` shows the policy.

## 0.1.26

- **Releases are made in the owner's name:** the release commit and tag no longer come from `github-actions[bot]`. An
  optional deploy key (`RELEASE_DEPLOY_KEY`) lets `main` require pull requests and checks while releases still work.
  New scripts `setup-release-key.ps1` and `apply-settings.ps1` set this up from your own computer.

## 0.1.25

- **Maintainer kit:** `RELEASING.md`, a `docs/` index and roadmap, git hooks and a `hygiene` pull request check that
  reject tool or bot signatures and non-noreply author emails.

## 0.1.24

- Automated release from merged main changes.

## 0.1.23

- **Release fix:** the SBOM attestation failed ("Unsupported SBOM format") because the SBOM was generated without its
  serial number. It now keeps it, the build job checks the required fields before publishing, and the deprecated
  `attest-sbom` action is replaced by `actions/attest`.

## 0.1.22

- **Verify what you download:** every release now has an SBOM (`acapilot-X.Y.Z-sbom.cdx.json`, CycloneDX) and, while
  the repository is public, signed GitHub build provenance for `acapilot.exe`, the zip and the package
  (`gh attestation verify <file> -R andetejas/acapilot`).
- **Safer release pipeline:** releases are built only from a tag on `main`; building and testing run with a read-only
  token in one job, and a separate publish job that runs no repository code holds the write token. Every GitHub
  Action is pinned to a commit SHA, and everything inside the executable is installed from a hash-locked file
  (`requirements/build.txt`). The version job reads the merge that started it, so two quick merges can no longer
  lose a `[minor]`. A nightly `pip-audit` scan checks the shipped dependencies.
- **Locked install folders on shared machines:** the Chocolatey install folder (`C:\ProgramData\acapilot`, on the
  machine PATH) and the package folder chosen in `install.ps1` can now only be changed by administrators, so a
  standard user on a shared AVD host cannot plant a package or DLL that an administrator later runs
  (`-KeepFolderPermissions` opts out). `acapilot doctor` warns when other users can write to either folder.
- **Unpinned images flagged:** apps whose image uses `:latest` or no tag show `!` after the TAG, a note in the
  preview and describe, and an information finding in **Why is it failing?**; `:unpinned` lists only those apps.
  Such an app can run different code after a restart or scale-out without anyone deploying.

## 0.1.21

- **Project governance files:** Code of Conduct, CODEOWNERS, pull request template, SUPPORT, GOVERNANCE and
  third-party notices, a named copyright holder in the licence, and a note in the README that acapilot is not a
  Microsoft product. New CodeQL, dependency-review and OpenSSF Scorecard workflows (all actions pinned by SHA). One
  project description everywhere (GitHub, package metadata, Chocolatey).

## 0.1.20

- **CI fix, one flaky test:** the "changed in Azure meanwhile" test could fail on slow runners because the second
  review screen opened before the test looked for the env screen. The test no longer waits for that screen.

## 0.1.19

- **CI fix, snapshots no longer age:** the "69d ago" text in the screen snapshots counted from the real date, so every
  pull request and main turned red once a day passed. Static mode now uses a fixed clock. Dependabot no longer opens
  pytest 9 / syrupy bumps that cannot be installed together with the snapshot plugin. Merging a Dependabot pull
  request no longer creates a release (the notes stay under Unreleased for the next real change).

## 0.1.18

- **Restart, start and stop are tracked by app:** progress no longer gets stuck on "stopping..." after the list
  refreshes, only one status check runs per app (fewer Azure calls), and `R` / `T` are refused while an operation is
  still running. Starting an app that scales to zero counts as done once Azure reports it running.
- **Safer writes:** a change that times out is no longer sent again automatically; acapilot says it may have been
  applied and re-reads the app. Env edits clear a fixed revision suffix (as `az containerapp update` does) so Azure can
  create the new revision, refuse a second save while the first is running, and check the whole container list
  (image, probes, sidecars) for changes made in Azure meanwhile.
- **Production warnings everywhere:** restart and shell (`x` / `X`) now show the PRODUCTION line too; a shell in
  production asks first. `:start` / `:stop` do exactly what they say (and tell you when the app is already there).
- **Logs keep going:** a stream that breaks shows "stream interrupted - reconnecting" and reconnects (up to 5 tries)
  instead of stopping silently; quiet containers no longer time out. Log Analytics system events keep their level, and
  Log Analytics throttling is retried.
- **More secrets masked:** passwords in URLs (`postgres://user:***@host`), GitHub, Slack, AWS and `sk-` tokens and
  storage SAS signatures. Compare fingerprints use a per-session key.
- **Small fixes:** `r` refreshes the app list (as help said), `R` is listed in help, opening logs twice quickly no
  longer stacks screens, in-memory log history is capped, `--write-config` no longer filters to `dev` by default, and an
  update folder starting with `@` works.
- **Tests and CI:** tests read the permanent notification history (not toasts that expire), every test runs with an
  isolated home folder, test dependencies are pinned (`constraints-test.txt`) so a new Textual release cannot break the
  build, jobs have a 20-minute limit and a per-test timeout, lint runs once, and the slowest waits are interruptible.

## 0.1.17

- **Themes and focus mode are really in now:** `--theme` / `theme_preset` (default, high-contrast, mono), `NO_COLOR`
  selecting mono, and `z` focus mode were announced in 0.1.11 but their code was left out of that merge. They are
  restored here, with their tests.

## 0.1.16

- **Start and stop a container app:** `T` on the app list or app details stops a running app or starts a stopped one
  (also `:start <app>` and `:stop <app>`). A confirmation names the app, the environment and what happens; the row shows
  "stopping..." / "starting..." until Azure confirms, or reports a timeout after 3 minutes. Needs the Contributor
  role; a 403 says so. Read-only environments (`*prd*`, `*prod*`, `*production*`) block it like a restart.
- **Edit environment variables:** in app details, tab 4, `e` edits the selected variable and `a` adds one. A review
  screen shows exactly what changes (secret-looking values stay hidden) and warns on production; Azure then creates a new
  revision. Variables that come from a secret are never shown or changed here. If the app changed in Azure meanwhile it
  is re-read and the review opens again. `Ctrl+Z` reverts the last change made on the screen. Read-only environments
  block editing.
- **Under the hood:** `start_app`, `stop_app` and `set_env` in the Azure client and the demo backend; a pure
  `envedit` module validates names and values and builds the change list.

## 0.1.15

- **Reliable test runs on slow machines:** every UI test now waits for the data it checks (list loaded, statuses read,
  screen open) instead of sleeping for a fixed time, which made the Windows builds on `main` fail. A guard test
  rejects new fixed waits, `ACAPILOT_MOCK_SLOW=<n>` makes the demo backend n times slower to prove it, and the Windows
  CI jobs run with it set to 3.

## 0.1.14

- **Log viewer:** jumping to a search match (`n` / `N`, `t`) now stays on the match even when lines are still arriving on a slow machine.

## 0.1.13

- **Log viewer:** `/` searches the log (plain text, or `re:pattern` for a regular expression) and highlights every match;
  `n` / `N` jump to the next / previous match and the status line shows "match 3/17"; `&text` keeps only matching
  lines. A bad regular expression is explained instead of failing.
- **Level chips:** `[1 ALL] [2 ERR] [3 WARN] [4 INFO]` with live counts, on keys `1`-`4` or by clicking; debug lines are
  now recognised (counted with INFO). `e` (errors only) stays in sync.
- **Follow and pause:** scrolling up pauses following by itself and shows "|| paused - 128 new - End to follow";
  `End`, `G` or `f` resumes.
- **Readable JSON lines:** `J` shows `{"level":"error","msg":"x","user":1}` as `ERROR x user=1` (copy and save keep the
  original text).
- **Jump to a time:** `t` asks for HH:MM (IST) and moves to the nearest line.
- **Copy for an incident chat:** `Y` copies Markdown (app, environment, revision, replica, source, window, counts,
  filters, lines) with tokens, keys and passwords masked. Plain `y` and save-to-file stay unmasked.
- **Footer:** the log screen shows six keys; the rest are in `?` help.

## 0.1.12

- Automated release from merged main changes.

## 0.1.12

- **Releases are more resilient:** the release workflow retries a failed test twice (a slow Windows runner no longer blocks a release); `release.yml` can be re-run from the Actions tab for an existing tag.

## 0.1.12

- Automated release from merged main changes.

## 0.1.11

- **Smoother screens:** the footer shows the six keys that matter on the current screen plus `? More`, and `?` opens
  help at the section for that screen. `j` / `k`, `Ctrl+D` / `Ctrl+U`, `G` and `Home` move in tables, logs and
  scroll views (not while a text box has focus). `g` stays Subscriptions.
- **Command bar with arguments:** `:logs billing`, `:why`, `:metrics`, `:describe`, `:compare <app>` (substring match,
  three best matches shown when it is ambiguous), `:env`, `:sub`, `:problems`, `:all`, with aliases and Tab completion.
- **You can see when data is fresh:** "updated 12s ago" and an ASCII spinner while loading; the first load without a
  cache says "Reading apps from Azure... (esc cancels)"; other screens show "reading..." and Esc leaves at once, late
  results are ignored.
- **Responsive columns:** at 110-139 columns BY and TAG are hidden, below 110 DEPLOYED and ENVIRONMENT as well, and
  NOTE takes the space. The preview still shows hidden values. New config key `columns = [...]` to choose them.
- **Your view is remembered:** environment, status filter, sort, preview, log wrap and the selected app come back at
  the next start (`~/.acapilot/view-state.json`, no secrets). `-e` wins; `--fresh` or `remember_view = false` turns it off.
- **Notification history:** `n` lists the last 100 messages (also in the Ctrl+P palette); repeated messages show once
  with a counter and stay on screen longer when they are warnings or errors.
- **Themes:** `--theme` / `theme_preset` = `default`, `high-contrast` or `mono`; `NO_COLOR` selects mono. Your `[theme]`
  overrides still apply on top.
- **Focus mode:** `z` hides the header and preview so tables, logs and charts get more rows; `z` or Esc restores.
- **Tests:** screen snapshots at 120x36 and 180x46 (Linux, Python 3.13 only); `ACAPILOT_STATIC=1` stops animations
  and freezes the clock for them. Refresh with `pytest tests/test_snapshots.py --snapshot-update`.

## 0.1.10

- **Logs work behind a corporate proxy:** if the live log stream is blocked, acapilot reads container and system logs
  from the environment's Log Analytics workspace over its own HTTPS connection (source label "Log Analytics, ~2-5 min
  delay"). Order: live stream, Log Analytics, `az` CLI. New `logs = "la"` / `--logs la` for Log Analytics only.
- **409 ErrorGeneratingAuthToken** is retried once, the token is cached for 50 seconds, and the fallbacks now continue
  with a plain explanation instead of stopping.
- **`acapilot fix-certs`** (`--check`, `--output`): exports the CAs Windows trusts, sets `ca_bundle`, and verifies with
  a real HTTPS request. Certificate verification stays on. The `az` fallback uses `~/.acapilot/ca-bundle.pem`
  automatically when no `ca_bundle` is set. TLS messages now point to this command.
- **`acapilot doctor`** gets a "Log stream token" check; its certificate checks point to `fix-certs`.
- **`[pipelines]` name map** in config.toml: a CI/CD service principal (full GUID or first 8 characters) shows as a
  readable name in Changes, the last-update line and the preview; a `deployedBy` tag holding a mapped id is translated
  too. The BY column still shows `CI`. Mistakes in the map appear in the config note.
- **Azure's own diagnostics in "Why is it failing?" (`w`):** detectors from "Diagnose and solve problems" appear as
  ok / warning / critical verdicts next to acapilot's findings, in the header and in the copied report (`y`). They load
  in the background and never slow the check down.
- Tests for the log-streaming and request code: `azure.py` coverage went from 61% to 95%.

## 0.1.9

- The portable Windows installer (`install.ps1 -Portable`) upgrades an existing per-user install correctly.

## 0.1.8

- **No more boxes with `?` on Windows:** Consolas and Lucida Console (the Windows console and AVD fonts) cannot
  draw the thin block characters used for charts, button edges and scroll bars. A new `glyphs` setting
  (`auto` | `unicode` | `safe`, also `--glyphs`) draws only characters those fonts have: charts use `░▒▓█`,
  rounded corners become square, `✔` becomes `√`. `auto`, the default, is safe on Windows. Each replacement is one
  cell wide, so columns stay aligned. `acapilot doctor` follows the same setting.
- **BY shows a readable short name** instead of two initials: up to four letters of the first name (`Alex`,
  `Sam`), with the surname initial when two people share it (`AleL`, `AleK`). Pipelines stay `CI`, managed
  identities `MI`.

## 0.1.7

- **Metrics and changes (`m`):** CPU, memory, requests, latency, replicas and restarts from Azure Monitor as text
  charts for the last hour, 6 hours or 24 hours (`1` `2` `3`), plus the app's changes from the Azure activity log
  for 90 days: who updated, restarted, started or stopped it, when, and whether it worked.
- The preview adds a **Last hour** line with small charts once the cursor rests on an app for a moment.
- **BY fills in without a tag:** apps without a `deployedBy` tag get the newest successful update's caller from the
  activity log, one app every few seconds; pipelines show `CI`, managed identities `MI`.
- Metrics and changes are read only for the selected app, reused for a minute, and skipped while Azure throttles.

## 0.1.6

- **Demo data is neutral:** `--mock` uses made-up names (`demo-aca-dev`, `billing-api`, …) instead of real
  environment and app names. Issue templates and a `CONTRIBUTING.md` guide were added.
- **More secrets masked:** the "Why is it failing?" screen and its copied report (`y`) now mask passwords,
  connection strings, tokens and keys that appear in container output or Azure events. Crash logs, `doctor`,
  the comparison and the diagnosis share one rule set (`masking.py`), which also recognises client secrets,
  account keys and private key blocks.
- **Every colour can be themed:** status colours (UP, FAILED, …), log badges, warning badges and backgrounds now
  follow `[theme]` in `config.toml`; the defaults are unchanged. New keys: `warn`, `deploying`, `stopped`, `muted`,
  `app`, `system`, `background`, `surface`, `panel`, `hover`, `focus`, `selection`.
- `SECURITY.md` describes what acapilot stores, what it masks and how to report a vulnerability.
- Behind the scenes: the real Azure client and the `--mock` backend follow one tested contract
  (`backend.AzureBackend`); config validation is checked against the settings; CI fails below 75% test coverage
  and now runs ShellCheck and PSScriptAnalyzer on the scripts; new tests for the command line and terminal helpers.

## 0.1.5

- **Works behind company proxies (AVD):** HTTPS now trusts the Windows certificate store, so certificates that
  Edge trusts work in acapilot too. `acapilot export-ca` writes those certificates to a PEM file for `ca_bundle`,
  the configured bundle is passed to the `az` log fallback, and `acapilot doctor` tests the Container Apps log
  host and explains a certificate failure.
- **Restart you can follow:** `R` restarts the selected app's active revision from the app list (and a chosen
  revision in app details) after confirmation. Progress stays on screen ("new replica 0/1 ready…") until a new
  ready replica is confirmed, or for at most 3 minutes; read-only environments still block restarts.
- **Who deployed:** a `BY` column shows initials from the app's `deployedBy` tag (full value in the preview);
  pipelines show `CI`, managed identities `MI`, and initials that collide get an extra letter.
- Times in the status bar are shown in IST, the status bar only counts the apps on screen, and the app has an icon.
- Daily Dependabot updates for Python dependencies and GitHub Actions, and a daily run of the full CI matrix.

## 0.1.4

- **No admin rights needed** (Azure Virtual Desktop, locked-down laptops): `install.ps1` run without admin rights
  now offers a per-user install (`%LOCALAPPDATA%\Programs\acapilot`, user PATH) instead of failing at the UAC
  prompt, and `U` in a per-user copy shows how to upgrade with the download link. The README explains the
  no-admin Azure CLI ZIP package.

## 0.1.3

- **`acapilot doctor`** checks the setup in one go and says how to fix each problem: config file, proxy and CA
  certificate, Azure CLI version and containerapp extension, sign-in, Azure access and the subscription filter,
  visible container apps, Chocolatey and the update folder, the terminal, and crash logs. Read-only; exit code 1
  when something must be fixed.
- **Crash safety net:** an unexpected error saves a crash log (`~/.acapilot/crash/`, last 10 kept) and shows a
  short message with its path instead of a Python traceback. The log has no local variables and masks anything
  that looks like a token, key or password.
- **Expired sign-in** is recognised (Azure CLI and ARM messages): one clear notice and a red status-bar badge,
  the last known data stays on screen, and the Azure CLI is not started again for every call until you press L.
- **One failing subscription no longer hides the others:** when Resource Graph refuses the whole list because of
  one subscription, acapilot asks each subscription separately and names the one that failed.
- **Watchdog:** a refresh that hangs for 3 minutes is abandoned and started again.
- **Config typos never stop acapilot:** a wrong value falls back to its default and a notice names it.

## 0.1.2

- **Compare environments (`c`).** Select an app and press `c` to see it next to the same app in another
  environment (DEV ↔ UAT): image, revisions and traffic, CPU and memory, scaling rules, environment variables,
  Key Vault references, probes, ingress and identity. Values that differ only by the environment name are marked
  as expected. Secret values are never read; values that look like secrets are masked and compared by fingerprint.
  `y` copies the differences for a ticket.
- **Why is it failing? (`w`) reads every replica.** Container output from up to 6 replicas is read in parallel
  (one auth call instead of three per replica), similar errors are grouped with a count and first/last time,
  and each count says which log window it covers. "Started after the deployment" is claimed only when the
  window reaches back that far.
- While the diagnosis is open, logs are read again every 45 seconds and kept in memory for the session, so the
  history grows during an investigation. Nothing is written to disk.
- Every finding shows a confidence: HIGH for Azure's own state, MEDIUM for system events or a large log window,
  LOW for a few log lines.

## 0.1.1

- **1.0.0 was released by mistake and is withdrawn.** The version bump read "[major]" from a commit description
  inside the pull request instead of only from its title. Only the pull request title counts now, and the version
  line continues at 0.1.1. The update check never offers 1.0.0, and a 1.0.0 install is offered the current 0.1.x
  version with `U`; `install.ps1` moves a 1.0.0 package out of the package folder like the retired 0.9.x ones.
- GitHub Actions use Node.js 24 versions of checkout, setup-python, setup-nuget and the release action (Node.js 20
  is deprecated on GitHub runners).
- The app table now reconciles rows in place, preserves selection, and sorts by clicking a column header or using `s` / `S`.
- Startup can show a local, identity-scoped inventory snapshot while Azure refreshes it; cached data is marked stale and
  excludes revision templates and secret values.
- `Ctrl+P` searches apps and common app actions. App details refresh during rollouts and for a short period after restart.

## 0.1.0

- **Versioning restarts at 0.1.0** for the public repository and team rollout. Each merge to `main` now releases the
  next patch version; `[minor]` or `[major]` in the pull request title bumps further.
- The update check (`U`) ignores the retired 0.5-0.9.x builds and pins the upgrade to the exact version it offers,
  so an old 0.9.x package left in a feed or folder is never picked.
- `install.ps1` moves retired 0.9.x packages out of the package folder (into `retired-0.9\`, nothing is deleted)
  and allows the one-time move from 0.9.x to 0.1.x, which Chocolatey otherwise treats as a downgrade.
- New README: what acapilot is, the languages and tools it uses, how to install and use it, how it works, and the
  release flow.

## Before 0.1.0 (retired builds 0.5.0 - 0.9.25)

These private builds are kept here for history. They are not offered as upgrades; install 0.1.0 or later instead.

### 0.9.25

- Cleaner main screen: the header takes 4 lines instead of 9, and the key hints fit on one line at the bottom (`?` lists them all).
- A preview panel under the app list shows the selected app's environment and type, region, URL, active revisions, deployment time and the top "why is it failing" finding; `v` hides it.
- Search is always visible (`/`), and filter pills for **Status**, **Environment type** (Express, Workload profiles, Consumption only) and **Region** open with `f`, like the Container Apps portal; `F` clears them.
- The ENVIRONMENT column is hidden while one environment is selected.
- Every status has a symbol (● UP, ◌ DEPLOYING, ▲ REV-FAIL, ✖ FAILED, …) and DEPLOYING has its own colour.
- The IMAGE column became TAG (`1.0.109849`), and DEPLOYED reads `1d ago · 22 Sep 11:14`.

- Fix a false "Azure is throttling" warning and 5-second freezes: Resource Graph's normal quota (15 queries per 5 seconds) was mistaken for near-throttling, pausing every Azure call after each list refresh. Now acapilot waits only when that window is actually used up, and warns only after a real HTTP 429.
- The status bar shows when the list was updated, the refresh interval, how many apps and subscriptions are in view and how many Azure calls were made; a short warning appears only after real throttling.
- Problems no longer counts apps that are deploying (shown separately), the IMAGE column fits full tags, and the app screen shows revision suffixes (for example `--0000123`) instead of two truncated names.

### 0.9.24

- Far fewer Azure calls, to stop HTTP 429 throttling: revisions are re-read only for new or changed apps, every minute for apps with a problem, and every `status_refresh` seconds (default 300) for healthy ones, instead of every app on every refresh (about 10x fewer calls on large subscriptions). `r` still re-reads everything.
- When Azure throttles, acapilot halves its parallel calls and grows them back slowly, keeps the last known status instead of showing UNKNOWN, and says so in the status bar.
- The adaptive refresh interval now really slows the refresh when Azure is slow (it only showed a message before).
- Smoother screen: status updates and log lines are drawn in batches, only the visible log view is updated, and the logo, pet and clock no longer redraw when hidden or after the start-up animation.

- Logs show the app's output and Azure's system events (scaling, image pulls, probes, restarts) in one view. Each line is tagged **App** or **System** and **OUT**, **ERR** or **STS**, as in the Container Apps portal; `a` switches between both, app only and system only.

### 0.9.23

- Releases also publish the package to the repository's private GitHub Packages feed, and check that Chocolatey can search and install from it (reported in the run summary; it does not block the release). The README explains the one-time developer setup.
- Package metadata links the repository again (`repository` element), which GitHub Packages uses to keep the package private with the repository.

- Distribution is internal only: the release workflow refuses to push to the public Chocolatey Community Repository or nuget.org, and the README says how to share acapilot inside the organization.

### 0.9.22

- Fix the Chocolatey package's install script, which failed in Windows PowerShell 5.1 because of non-ASCII dashes (0.9.21 was stopped by the new install check before publishing). A test now keeps every PowerShell script ASCII-only and parseable.
- Package metadata: drop the `repository` element (Chocolatey warning CHCU0002) without adding Chocolatey-only elements that `nuget pack` rejects; `projectUrl` still links the repository.
- Tests now validate the package against NuGet's own schema, run the whole release pipeline (package, zip, install) with stand-ins, and check that every module is in the executable build.

### 0.9.21

- Releases now ship one zip, `acapilot-X.Y.Z-windows.zip` (with a `.sha256`), instead of a bare `acapilot.exe`. It contains the Chocolatey package, `install.ps1` and `INSTALL.txt`.
- New `install.ps1`: asks where to keep acapilot packages (default `C:\packages\acapilot`, network shares work), copies the package there, registers it as Chocolatey source `acapilot-local`, installs or upgrades acapilot, and saves `update_source`. Falls back to a portable install without Chocolatey.
- When `U` finds no package and no folder is configured, acapilot asks where the packages are kept and saves it to the config file.
- The config file is read even when saved with a byte-order mark (Notepad, Windows PowerShell).
- Every pull request now builds the release zip and installs it with Chocolatey on Windows, so packaging problems are caught before merging; releases run the same check before publishing.
- The update hint now shows a Windows folder in single quotes (`update_source = 'C:\packages\acapilot'`); the double-quoted example it showed before made the config file unreadable.

### 0.9.20

- Fix update checks for installs from a local package folder: `update_source` now accepts Windows folder and network paths (for example `C:\packages`), which were rejected before.
- Pressing `U` with no update pending now says which source it checked and the newest version there, or why the check failed, instead of only "latest version".
- The release workflow can push each new package to an internal Chocolatey/NuGet feed when `INTERNAL_FEED_URL` and `INTERNAL_FEED_API_KEY` secrets are set.

### 0.9.19

- New **Why is it failing?** screen (`w` in the apps list and app screen): a plain-language diagnosis from revisions, replica and container state, Azure system events and recent error output, with evidence and next steps for each finding. `l` opens the culprit's logs and `y` copies the report.
- Secret values can no longer be revealed in read-only environments (production by default), matching the documented policy.
- `--parallel` now controls how many Azure calls run at once (default 4, maximum 32); retries back off without holding a slot.
- Python 3.10: the config file is read with `tomli` instead of being ignored.
- Log markers stay visible in errors-only view and are no longer included in copied or saved logs.
- Help and header clean-up: no duplicate help entries; the second header row is now labelled Scope.
- The rebrand helper moved to `tools/rename.py` and is no longer packaged.

### 0.9.18

- Apps list now shows a **DEPLOYED** column (IST date/time and age of the newest active revision) instead of the revision names; open an app to see its revisions.
- Replace the header's Refresh row with the app **Version**, shown under Problems.
- Show an IST clock in the bottom-right corner of every screen.
- Logo credit now reads "by Ande", and the logo box is rebuilt so every row has the same width (fixes the stray left border and missing right border on the title row).
- Add update notifications for installs from an internal Chocolatey feed: a startup check, a header hint, and `U` to upgrade through an elevated `choco upgrade` window. Configure with `check_updates` and `update_source`, or `--no-update-check` and `--update-source`.

### 0.9.17

- Automated release from merged main changes.

### 0.9.16

- Automated release from merged main changes.

### 0.9.15

- Add a documented release checklist for keeping README and changelog content aligned.
- Add optional enterprise/private CA bundle support without disabling TLS verification.
- Add a Chocolatey install/uninstall path that cleans the real executable directory and machine PATH.
- Replace resource-group context selection in the main TUI flow with searchable subscription switching.
- Add `: sub <name>` command support and clarify Windows upgrade paths.

### 0.9.10

- Fixed the README workflow badge and removed references to nonexistent workflow paths.
- Published the Windows executable and NuGet package from the merged `main` commit.

### 0.9.9

- Fixed dark-terminal log selection by using readable high-contrast selection colors.

### 0.9.8

- Simplified the production README with current install, authentication, context switching, log, and architecture guidance.
- Normalized Azure log timestamps to `YYYY-MM-DD HH:MM:SS`.
- Added `m` markers for long-running log tails.
- Kept TLS verification enabled and added a concise Azure CLI fallback when REST log endpoints are rejected.

### 0.9.6

- Added a TUI context picker that refreshes subscriptions and resource groups from Azure.
- Added subscription-aware resource-group selection.
- Added a clear local clone, virtual-environment, mock-mode, test, login, and startup guide.
- Published the Windows executable and NuGet package from the merged `main` commit.

### 0.9.0 — First packaged release
- Installable Python package with `pipx` and a self-contained Windows executable
- NuGet package and GitHub Release workflow for Windows developers
- Mock mode, Azure authentication, bounded pagination and safer log process cleanup

### 0.8.0 — Phase 1: harden the foundation
- Split the single file into an installable package (`pipx install .`, `acapilot` command)
- Config file `~/.acapilot/config.toml` (`--write-config` to create one)
- Read-only environments: restarts, shells and secret values blocked in prod by default
- `--debug` log with every Azure call, status, timing and `x-ms-request-id`
- Test suite (status engine, log colouring, config, Azure retries, UI smoke tests) and CI for GitHub Actions and Azure Pipelines
- `--version`, `--read-only`, theme overrides from config

### 0.7.1
- Per-environment status loading, retry/backoff on throttling, debounced redraws,
  adaptive refresh, never-blank detail screen, per-app context, API call counters

### 0.7.0
- k9s-style skin: header info block, key hints, logo, framed titles, breadcrumbs,
  `:` commands, environment number keys, `?` help

### 0.6.0
- Shell in a new terminal tab, selectable and copyable logs, save to file,
  image columns, describe screen (service, containers, env vars, secrets, scale, JSON)

### 0.5.0
- First TUI: app list with status, revisions and replicas, live logs with fallback,
  log colouring, exec, restart, mock mode







































