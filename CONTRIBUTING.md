# Contributing

Thanks for helping improve ACAPILOT. Bug reports, focused fixes, tests, and feature proposals are welcome.

## Development setup

Requirements: Python 3.10 or newer and Git. Azure access is not needed for the test suite.

```bash
git clone https://github.com/andetejas/acapilot.git
cd acapilot
python -m venv .venv
source .venv/bin/activate          # Windows: .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m acapilot --mock          # try the app with offline sample data
python -m pytest -q            # or: python -m pytest -n 4  (parallel, about 4x faster; needs pytest-xdist from .[dev])
python -m ruff check src tests
```

## Git hooks and identity

Run `sh scripts/install-hooks.sh` (or `.\scripts\install-hooks.ps1` on Windows) once per clone. The commit hook
rejects tool, assistant or bot signatures in messages and any author email that is not your GitHub noreply address
(`<id>+<username>@users.noreply.github.com`). The same check runs on pull requests as the `hygiene` job.

## Making a change

1. Branch from the latest `main` and keep the change focused.
2. Add or update tests for behavior changes. Keep tests offline and use mock Azure data.
3. Add a concise user-facing note under **Unreleased** in `CHANGELOG.md` for changes that affect users.
4. Run `python -m ruff check src tests` and `python -m pytest -q`.
5. Open a pull request to `main` and describe the problem, solution, and verification.

## Packaging notes

- Add every new Python module to `acapilot.spec`; a test verifies the PyInstaller import list.
- Keep PowerShell scripts ASCII-only for Windows PowerShell 5.1 compatibility.
- Never commit credentials, private endpoints, or real organization/resource identifiers. Use reserved example
  domains such as `example.invalid` in fixtures.
- Do not disable TLS verification to work around certificate problems.
- Releases install everything that ships from `requirements/build.txt` (every package pinned with a SHA-256 hash).
  After changing dependencies in `pyproject.toml` or `requirements/*.in`, run `pip install uv` and
  `scripts/lock-deps.sh`, then commit the regenerated `requirements/*.txt`. Keep `textual` and `rich` at the same
  versions as `constraints-test.txt` (a test checks this), so what ships is what the snapshots were drawn with.
- Pin new GitHub Actions to a full commit SHA with the version as a comment
  (`uses: owner/action@<40-hex sha> # v1.2.3`); a test rejects tags such as `@v5`. The release `publish` job must
  stay free of checkout and repository scripts.

## Reporting issues

Use the Bug report or Feature request form in GitHub Issues. Remove credentials, tenant or subscription IDs,
private hostnames, and other organization-specific information before including logs or screenshots.

## Screen snapshots

`tests/test_snapshots.py` compares SVG screenshots of the main screens at 120x36 and 180x46. They run only on Linux with
Python 3.13 (other systems draw text differently) and set `ACAPILOT_STATIC=1` so animations stop and the clock is fixed.
After an intended UI change run `pytest tests/test_snapshots.py --snapshot-update` and review the SVG diff in the PR.

## Waiting in UI tests

Never `await pilot.pause(<seconds>)` and then assert: it passes on a fast laptop and fails on a slow Windows runner.
Wait for the condition instead: `assert await wait_until(pilot, lambda: ...)` (`from test_ui import wait_until`).
A short pause is allowed only before checking that something did NOT happen; mark it `# settle: <reason>`.
Type into a box with `await type_into(pilot, "#input-id", "text")`: it waits until the box has focus and holds
the text (keys pressed right after opening a box can land in another widget on a slow runner).
`tests/test_no_fixed_waits.py` enforces both rules. To simulate a slow runner locally:
`ACAPILOT_MOCK_SLOW=12 pytest -n 4 --dist load`.
