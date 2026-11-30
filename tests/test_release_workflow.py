"""Guards for the version workflow: bot commits and Dependabot bumps must never cut a release."""
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "version-on-main.yml"


def test_dependabot_and_bot_commits_do_not_release():
    text = WORKFLOW.read_text(encoding="utf-8")
    for needle in ("github-actions[bot]", "dependabot[bot]", "Build(deps", "[skip ci]"):
        assert needle in text, f"version-on-main.yml no longer skips: {needle}"
