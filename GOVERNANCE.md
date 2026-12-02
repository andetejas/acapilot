# Governance

acapilot is maintained by [@andetejas](https://github.com/andetejas), who makes the final call on direction, releases
and what gets merged.

## How changes happen

- Every change is a pull request; `main` is protected (no direct pushes, no force pushes, squash merge only).
- Checks must pass: tests on Linux and Windows, lint, shell and PowerShell checks, and the packaging build.
- Every merge to `main` releases the next patch version. `[minor]` or `[major]` in the pull request title makes a
  bigger step. Release notes come from `CHANGELOG.md`.
- Dependabot updates keep dependencies and GitHub Actions current. They never create a release by themselves.

## Releases and supply chain

Releases are built by GitHub Actions from a tag on `main` in a read-only build job, with hash-locked build
dependencies and SHA-pinned actions. Each release carries an SBOM and build provenance attestations. See
[SECURITY.md](SECURITY.md).

## Becoming a maintainer

Contributors who send several good pull requests may be invited as maintainers. Maintainers can review and merge;
only the owner changes repository settings, rulesets and release credentials.

## Conduct and disagreements

Everyone follows the [Code of Conduct](CODE_OF_CONDUCT.md). Technical disagreements are settled by discussion in the
issue or pull request; if there is no consensus, the owner decides.
