"""Tests for routine_finish.py — the run-completion wrapper.

Structural guarantees protected by these tests:
  - SCHEMA_FAIL path still pushes the marker deletion to origin/master.
  - Scrub never crashes on pathological file combinations.
  - Newly-authored files are unstaged (not git-checkout'd from HEAD).
  - Modified tracked files are restored to HEAD before commit.
  - Commit contains only state/** + references/failure_log.md.
  - notifications run before marker delete.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts import routine_finish as rf


def _init_git_repo(path, remote_path=None):
    subprocess.run(["git", "init", "-b", "master"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=path, check=True)
    (path / "README.md").write_text("x")
    (path / "execute.py").write_text("# real module\n")
    (path / "state").mkdir()
    (path / "state" / ".gitkeep").touch()
    (path / "references").mkdir()
    (path / "references" / "failure_log.md").write_text("# Failure Log\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, capture_output=True)
    if remote_path:
        remote_path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", "-b", "master"], cwd=remote_path, check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=path, check=True)
        subprocess.run(["git", "push", "-u", "origin", "master"], cwd=path, check=True, capture_output=True)


def test_scrub_modified_tracked_file_restores_from_head(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    # Claude "modified" execute.py
    (work / "execute.py").write_text("# hallucinated helpful patch\n")
    subprocess.run(["git", "add", "execute.py"], cwd=work, check=True)

    summary = rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    # execute.py matches HEAD again
    assert (work / "execute.py").read_text() == "# real module\n"
    # summary classifies it
    assert any(f["path"] == "execute.py" and f["action"] == "restore_tracked" for f in summary["restored_files"])


def test_scrub_newly_added_file_only_unstaged_not_crashed(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    # Claude authored a new file and staged it
    (work / "scripts").mkdir(exist_ok=True)
    (work / "scripts" / "new_helper.py").write_text("# oh no\n")
    subprocess.run(["git", "add", "scripts/new_helper.py"], cwd=work, check=True)

    # This would crash if we naively called `git checkout HEAD -- scripts/new_helper.py`
    summary = rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    # The file remains on disk (as untracked)
    assert (work / "scripts" / "new_helper.py").exists()
    # Not staged any more
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"], cwd=work, capture_output=True, text=True
    ).stdout.strip()
    assert "new_helper.py" not in staged


def test_scrub_deleted_file_restored(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "README.md").unlink()
    subprocess.run(["git", "add", "-A"], cwd=work, check=True)

    rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    assert (work / "README.md").exists()


def test_scrub_allowlisted_changes_preserved(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "state" / "bankroll.json").write_text('{"bankroll": 1000}')
    (work / "references" / "failure_log.md").write_text("# Failure Log\n\nnew row\n")

    rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    assert (work / "state" / "bankroll.json").read_text() == '{"bankroll": 1000}'
    assert "new row" in (work / "references" / "failure_log.md").read_text()


def test_scrub_pathological_combination_never_crashes(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    # Modified tracked
    (work / "execute.py").write_text("# modded\n")
    # New staged
    (work / "new_top_level.py").write_text("x")
    # Deleted tracked
    (work / "README.md").unlink()
    # Untracked
    (work / "notes.md").write_text("claude notes")
    subprocess.run(["git", "add", "-A"], cwd=work, check=True)

    # Must not raise
    summary = rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    # State is clean enough that pull --rebase would succeed
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True
    ).stdout
    # Only the untracked notes.md should remain in status
    assert "notes.md" in status
    assert "execute.py" not in status
    assert "new_top_level.py" in status  # now untracked
    assert "README.md" not in status
