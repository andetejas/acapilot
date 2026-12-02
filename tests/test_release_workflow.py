"""Guards for the version workflow: bot commits and Dependabot bumps must never cut a release."""
from pathlib import Path

WORKFLOW = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "version-on-main.yml"


def test_dependabot_and_bot_commits_do_not_release():
    text = WORKFLOW.read_text(encoding="utf-8")
    for needle in ("github-actions[bot]", "dependabot[bot]", "Build(deps", "[skip ci]"):
        assert needle in text, f"version-on-main.yml no longer skips: {needle}"


# ---- 0.1.20 release safety: these guard the supply-chain rules so a later edit cannot quietly undo them.
import re  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def _jobs(name):
    """{job name: its text} for a workflow (top-level jobs are the 2-space keys under 'jobs:'). No YAML library is
    needed for these checks, so the test suite keeps its small set of dependencies."""
    text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([\w-]+):\n", text, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2], strict=False))


def test_every_action_is_pinned_to_a_full_commit_sha():
    for path in WORKFLOWS:
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.search(r"uses:\s*([^\s#]+)", line)
            if m and not m.group(1).startswith("./"):
                assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", m.group(1)), f"{path.name}: {line.strip()}"
                assert re.search(r"#\s*v\d", line), f"{path.name}: add the version as a comment: {line.strip()}"


def test_release_builds_read_only_and_publishes_without_repository_code():
    jobs = _jobs("release.yml")
    build, publish = jobs["build"], jobs["publish"]
    assert re.search(r"permissions:\n\s+contents: read\n\s+outputs:", build), "build job must be read-only"
    assert "needs: build" in publish
    for grant in ("contents: write", "id-token: write", "attestations: write"):
        assert grant in publish
    assert "actions/checkout" not in publish, "publish must not run repository code"
    assert not re.search(r"\.\\scripts|scripts/|pip install", publish), "publish must not run repository scripts"
    assert "actions/attest-build-provenance@" in publish and "actions/attest@" in publish and "sbom-path:" in publish
    assert "persist-credentials: false" in build and "fetch-depth: 0" in build
    assert "merge-base --is-ancestor HEAD origin/main" in build
    assert "--require-hashes" in build and "sbom.cdx.json" in build


def test_version_job_reads_the_commit_that_triggered_it():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "TRIGGER_SHA: ${{ github.sha }}" in text
    assert "git log -1 --pretty=%B $env:TRIGGER_SHA" in text


def test_lock_files_are_fully_hashed_and_match_the_test_pins():
    pins = {}
    for name in ("build.txt", "tools.txt"):
        text = (ROOT / "requirements" / name).read_text(encoding="utf-8")
        entries = re.findall(r"^([A-Za-z0-9_.-]+)==([^\s;]+)(.*?)(?=^\S|\Z)", text, re.M | re.S)
        assert entries, name
        for package, version, rest in entries:
            assert "--hash=sha256:" in rest, f"{name}: {package} has no hash"
            if name == "build.txt":
                pins[package.lower()] = version
    constraints = dict(re.findall(r"^([A-Za-z0-9_.-]+)==(\S+)", (ROOT / "constraints-test.txt").read_text(), re.M))
    for package in ("textual", "rich"):   # what the snapshots were drawn with must be what ships
        assert pins[package] == constraints[package], f"{package}: build.txt and constraints-test.txt differ"


def test_sbom_keeps_its_serial_number_for_the_attestation():
    """actions/attest rejects a CycloneDX file without serialNumber, which --output-reproducible removes."""
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    commands = [line for line in text.splitlines() if "cyclonedx-py" in line and not line.lstrip().startswith("#")]
    assert commands and not any("--output-reproducible" in line for line in commands)
    assert "serialNumber" in text   # the build job checks the field before the publish job needs it


def test_release_commit_is_made_in_the_owners_name_and_can_use_a_deploy_key():
    text = (ROOT / ".github" / "workflows" / "version-on-main.yml").read_text(encoding="utf-8")
    assert "git config user.email '95622126+andetejas@users.noreply.github.com'" in text
    assert "git config user.name 'github-actions[bot]'" not in text
    assert "ssh-key: ${{ secrets.RELEASE_DEPLOY_KEY }}" in text   # empty secret = the workflow token, as before
    assert "gh workflow run release.yml" in text                  # tag pushes of a [skip ci] commit do not start it


def test_release_can_be_started_by_hand_but_never_twice_for_a_release_commit():
    text = (ROOT / ".github" / "workflows" / "version-on-main.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text and "github.ref == 'refs/heads/main'" in text
    assert "Nothing to release" in text   # a manual run on a release commit exits before bumping


def test_a_failed_tag_push_is_retried_and_a_missing_tag_is_recovered():
    text = (ROOT / ".github" / "workflows" / "version-on-main.yml").read_text(encoding="utf-8")
    assert "foreach ($try in 1..3)" in text and "git push origin $tag" in text
    assert "has no tag; creating it" in text   # re-running the job after a lost tag repairs it
