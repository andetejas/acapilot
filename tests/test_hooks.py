"""The commit hooks and the CI signature check: they must reject signatures and accept ordinary commits."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "scripts" / "check-signatures.sh"
SH = shutil.which("sh")

pytestmark = pytest.mark.skipif(SH is None or sys.platform == "win32", reason="needs a POSIX shell")


def run_message(tmp_path, text):
    path = tmp_path / "msg.txt"
    path.write_text(text, encoding="utf-8")
    return subprocess.run([SH, str(CHECK), "message", str(path)], capture_output=True, text=True)


@pytest.mark.parametrize("text", [
    "Add a thing\n\n" + "Co-" + "authored-by: Someone <a@example.invalid>\n",
    "Fix it\n\n" + "Generated" + " with a tool\n",
    "Fix it\n\nhttps://example.invalid/code/" + "session" + "_01ABCDEF\n",
])
def test_signature_lines_are_rejected(tmp_path, text):
    result = run_message(tmp_path, text)
    assert result.returncode == 1 and "must not be in this repository" in result.stderr


def test_a_normal_message_passes(tmp_path):
    assert run_message(tmp_path, "Fix the log viewer scroll\n\nExplains why and how.\n").returncode == 0


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def commit(cwd, name, email, message):
    (cwd / "f.txt").write_text(message, encoding="utf-8")
    git(cwd, "add", "f.txt")
    git(cwd, "-c", f"user.name={name}", "-c", f"user.email={email}", "-c", "commit.gpgsign=false",
        "commit", "-q", "-m", message)


def test_range_check_flags_a_non_noreply_email(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    git(tmp_path, "init", "-q")
    commit(tmp_path, "A", "1+a@users.noreply.github.com", "first")
    commit(tmp_path, "A", "me@example.invalid", "second")
    result = subprocess.run([SH, str(CHECK), "range", "HEAD~1..HEAD"], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 1 and "noreply" in result.stderr


def test_range_check_accepts_noreply_commits(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    git(tmp_path, "init", "-q")
    commit(tmp_path, "A", "1+a@users.noreply.github.com", "first")
    commit(tmp_path, "A", "1+a@users.noreply.github.com", "second")
    result = subprocess.run([SH, str(CHECK), "range", "HEAD~1..HEAD"], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
