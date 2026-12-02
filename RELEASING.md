# Releasing

Releases are automatic. You do not tag or build anything by hand.

## How a release happens

1. A pull request is squash-merged into `main`.
2. `version-on-main.yml` reads the merged commit, picks the next version, moves the **Unreleased** notes in
   `CHANGELOG.md` under it, commits `chore: release vX.Y.Z [skip ci]`, tags `vX.Y.Z` and starts `release.yml`.
   Patch is the default; put `[minor]` or `[major]` in the pull request title for a bigger step. Merges that are
   Dependabot updates, or whose message has `[skip ci]`, do not release.
3. `release.yml` has two jobs. **build** (read-only token) checks the tag is on `main`, runs the tests, builds
   `acapilot.exe`, the NuGet package and the zip from hash-locked dependencies, writes the SBOM and hands the files
   over. **publish** (write token, no checkout) signs build provenance, attests the SBOM, pushes the package to your
   internal feed if `INTERNAL_FEED_URL` / `INTERNAL_FEED_API_KEY` are set, and creates the GitHub Release.

Before merging: notes under **Unreleased**, checks green, and nothing in the commits that identifies a tool or a
personal email (the `hygiene` check and `.githooks/commit-msg` enforce this).

## If a merge did not start a release

Actions > **Version and release** > **Run workflow** (branch `main`). It releases what is on `main`, and does nothing if
the tip is already a release commit. Merge notes that were waiting under **Unreleased** go out with it.

## If a release fails

- Look at the failed step in the **Release** run (Actions tab). The tag already exists; nothing was published unless
  the failing step is after "Publish".
- Fix the cause in a normal pull request. Merging it makes the **next** patch release (for example 0.1.22 failed, 0.1.23
  fixed it). The tag of the failed version stays and has no GitHub Release; tags are protected and are not deleted.
- Re-running the failed run only helps when the cause was temporary (a runner, a network error), because it uses the
  workflow files from that tag.
- To build an existing tag again without code changes: Actions > Release > **Run workflow**, choosing that tag.

## Check a download

```powershell
gh attestation verify .\acapilot.exe -R andetejas/acapilot        # build provenance
Get-FileHash .\acapilot-X.Y.Z-windows.zip -Algorithm SHA256        # compare with the .sha256 file in the release
```

The release also has `acapilot-X.Y.Z-sbom.cdx.json`, a CycloneDX list of every package inside the executable.

## Settings and secrets

- Optional secrets `INTERNAL_FEED_URL` and `INTERNAL_FEED_API_KEY` (Settings > Secrets and variables > Actions) publish
  the package to a private Chocolatey feed. Nothing is pushed to public feeds.
- Optional secret `RELEASE_DEPLOY_KEY`: when set, the version job pushes the release commit and tag with this SSH deploy
  key, in the owner's name (not a bot's). That lets the `main` ruleset require pull requests and checks while still
  allowing the release commit, because a deploy key can be a bypass actor and the Actions token cannot. Create it
  with `scripts/setup-release-key.ps1`, then run `scripts/apply-settings.ps1 -Strict`.
- `scripts/apply-settings.ps1` re-applies the repository settings and rulesets (run `-DryRun` first).

## Do not

- Create or move `v*` tags by hand, or force-push `main`.
- Edit the version in `pyproject.toml` by hand; the version job does it.
- Skip checks to release faster. A release that fails in `build` costs a patch number, not a rollback.
