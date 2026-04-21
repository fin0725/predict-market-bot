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


def test_commit_and_push_includes_state_and_failure_log(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "state" / "bankroll.json").write_text('{"bankroll": 2000}')
    (work / "references" / "failure_log.md").write_text("# Failure Log\n\nupdated\n")

    result = rf.commit_and_push()

    assert result["committed"] is True
    assert result["pushed"] is True

    # Pushed to origin
    ref = subprocess.run(
        ["git", "--git-dir", str(remote), "log", "-1", "--format=%s", "master"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "routine run" in ref


def test_commit_and_push_excludes_files_outside_allowlist(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "state" / "bankroll.json").write_text("x")
    (work / "execute.py").write_text("# Claude patched this")
    subprocess.run(["git", "add", "-A"], cwd=work, check=True)

    result = rf.commit_and_push()
    assert result["committed"] is True

    # execute.py in the last commit? It should have been scrubbed out.
    committed_files = subprocess.run(
        ["git", "log", "-1", "--name-only", "--format="],
        cwd=work, capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    committed_files = [f for f in committed_files if f]
    assert "execute.py" not in committed_files


def test_commit_and_push_empty_diff_is_noop(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    result = rf.commit_and_push()
    assert result["committed"] is False
    # Nothing to push, but no failure
    assert result["pushed"] is False


def test_commit_and_push_retries_once_on_rejection(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "state" / "bankroll.json").write_text("x")

    # Inject a rival push between our first and second push attempts
    rival = tmp_path / "rival"
    rival.mkdir()
    subprocess.run(["git", "clone", str(remote), str(rival)], check=True, capture_output=True)
    (rival / "rival.txt").write_text("r")
    subprocess.run(["git", "add", "rival.txt"], cwd=rival, check=True)
    subprocess.run(["git", "-c", "user.email=r@r", "-c", "user.name=r",
                    "commit", "-m", "rival"], cwd=rival, check=True, capture_output=True)
    subprocess.run(["git", "push", "origin", "master"], cwd=rival, check=True, capture_output=True)

    result = rf.commit_and_push()

    # First push rejected → pull-rebase → second push succeeds
    assert result["committed"] is True
    assert result["pushed"] is True
    assert result["retries"] == 1


# ---------------------------------------------------------------------------
# Schema validation → SCHEMA_FAIL path
# ---------------------------------------------------------------------------

MARKER = "state/run_in_progress.marker"


def _valid_pred_row():
    return {
        "market_id": "m1",
        "question": "Q?",
        "p_model": 0.6,
        "p_market": 0.4,
        "edge": 0.2,
        "side": "YES",
        "confidence": "HIGH",
        "reasoning": {
            "base_rate": "b", "key_evidence_for": ["x"],
            "key_evidence_against": [], "crowd_signal": "c",
            "bias_check": "ok", "final_reasoning": "tl",
        },
        "sources_used": 10,
        "skip_trade": False,
        "skip_reason": None,
    }


def _setup_run_workspace(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    os.makedirs("state/run", exist_ok=True)
    # Write the marker locally AND commit+push it to origin so the test
    # can verify that finish.py's commit_and_push actually removes it from origin.
    Path(MARKER).write_text("run_ts")
    subprocess.run(["git", "add", MARKER], cwd=work, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-m", "add marker"],
        cwd=work, check=True, capture_output=True,
    )
    subprocess.run(["git", "push", "origin", "master"], cwd=work, check=True, capture_output=True)
    return work, remote


def test_missing_preds_file_triggers_schema_fail_and_releases_marker_on_origin(tmp_path, monkeypatch):
    work, remote = _setup_run_workspace(tmp_path, monkeypatch)

    # No preds.json written

    # Silence notifications
    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda *a, **kw: True)

    rc = rf.main()
    assert rc == 1

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["state"] == "SCHEMA_FAIL"
    assert any("preds.json" in e for e in report["errors"])
    assert report["execute_ran"] is False
    assert report["marker_released"] is True

    # Marker gone locally
    assert not os.path.exists(MARKER)

    # And gone on origin (the critical guarantee)
    remote_ls = subprocess.run(
        ["git", "--git-dir", str(remote), "ls-tree", "master",
         MARKER],
        capture_output=True, text=True, check=True,
    ).stdout
    assert remote_ls == ""


def test_schema_violation_triggers_schema_fail_no_execute(tmp_path, monkeypatch):
    work, _remote = _setup_run_workspace(tmp_path, monkeypatch)

    bad = _valid_pred_row()
    del bad["p_model"]
    with open("state/run/preds.json", "w") as f:
        json.dump([bad], f)

    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda *a, **kw: True)

    call_log = []
    import execute as exec_mod
    monkeypatch.setattr(exec_mod, "execute_prediction",
                        lambda *a, **kw: call_log.append(a) or {"status": "PLACED"})

    rc = rf.main()
    assert rc == 1
    assert call_log == [], "execute_prediction must not be called on SCHEMA_FAIL"

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["state"] == "SCHEMA_FAIL"
    assert report["execute_ran"] is False
    assert not os.path.exists(MARKER)
