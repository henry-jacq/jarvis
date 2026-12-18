"""Built-in tools that shell out must survive non-ASCII output."""

import shutil
import subprocess

import pytest

from jarvis.engine.tools.builtin import git_diff

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(repo, *args):
    subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                   cwd=repo, check=True, capture_output=True)


def test_git_diff_returns_utf8_changes(tmp_path):
    _git(tmp_path, "init", "-q")
    notes = tmp_path / "notes.md"
    notes.write_text("keys\n", encoding="utf-8")
    _git(tmp_path, "add", "notes.md")
    _git(tmp_path, "commit", "-q", "-m", "init")
    # "←" is E2 86 90 in UTF-8; 0x90 is undefined in cp1252, the Windows default.
    notes.write_text("keys: ← → 🖥 தமிழ்\n", encoding="utf-8")

    result = git_diff(str(tmp_path))

    assert result["status"] == "success"
    assert "+keys: ← → 🖥 தமிழ்" in result["diff"]


def test_git_diff_reports_a_clean_tree(tmp_path):
    _git(tmp_path, "init", "-q")
    assert git_diff(str(tmp_path))["diff"] == "No changes detected."
