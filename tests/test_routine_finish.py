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


def test_scrub_skips_when_dev_mode_env_set(tmp_path, monkeypatch):
    """POLYBOT_DEV_MODE=1 makes scrub a no-op so a developer's WIP edits to
    .py / tests / config aren't wiped by a routine cycle that fired in
    parallel. The cloud routine never sets this var, so cloud-side scrub
    remains strict."""
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("POLYBOT_DEV_MODE", "1")

    # Developer mid-edit on a sacred file
    wip_content = "# DEVELOPER WIP — must survive\n"
    (work / "execute.py").write_text(wip_content)
    subprocess.run(["git", "add", "execute.py"], cwd=work, check=True)

    summary = rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    # File untouched
    assert (work / "execute.py").read_text() == wip_content, "dev WIP was wiped"
    # Summary signals it skipped
    assert summary.get("dev_mode_skipped") is True
    assert summary["restored_files"] == []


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


# ---------------------------------------------------------------------------
# process_lessons — Task 13
# ---------------------------------------------------------------------------

def _write_pending_stubs(stubs):
    os.makedirs("state", exist_ok=True)
    with open("state/pending_postmortems.jsonl", "w") as f:
        for s in stubs:
            f.write(json.dumps(s) + "\n")


def _valid_lesson(market_id="m1"):
    return {
        "market_id": market_id,
        "date": "2026-04-21",
        "question": "Q?",
        "predicted": 0.7,
        "outcome": 0,
        "loss": 5.0,
        "category": "overconfidence",
        "lesson": "We overweighted Reddit.",
    }


def test_all_lessons_matched_clears_pending(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m1", "question": "Q1?", "predicted": 0.7, "actual": 0, "queued_at": "t"},
        {"market_id": "m2", "question": "Q2?", "predicted": 0.3, "actual": 1, "queued_at": "t"},
    ])

    result = rf.process_lessons([_valid_lesson("m1"), _valid_lesson("m2")])

    assert result["stubs_pending_at_start"] == 2
    assert result["lessons_received"] == 2
    assert result["lessons_matched"] == 2
    assert result["lessons_orphaned"] == 0
    assert result["stubs_remaining_after"] == 0
    # File empty or removed
    remaining = []
    if os.path.exists("state/pending_postmortems.jsonl"):
        remaining = [json.loads(l) for l in open("state/pending_postmortems.jsonl") if l.strip()]
    assert remaining == []


def test_partial_match_preserves_unprocessed(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m1", "question": "Q1?", "predicted": 0.7, "actual": 0, "queued_at": "t"},
        {"market_id": "m2", "question": "Q2?", "predicted": 0.3, "actual": 1, "queued_at": "t"},
        {"market_id": "m3", "question": "Q3?", "predicted": 0.5, "actual": 0, "queued_at": "t"},
    ])

    # Claude only produced 2 of 3 lessons — for m1 and m3
    result = rf.process_lessons([_valid_lesson("m1"), _valid_lesson("m3")])

    assert result["lessons_matched"] == 2
    assert result["stubs_remaining_after"] == 1

    remaining = [json.loads(l) for l in open("state/pending_postmortems.jsonl") if l.strip()]
    assert len(remaining) == 1
    assert remaining[0]["market_id"] == "m2"


def test_orphan_lesson_logged_not_appended(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m1", "question": "Q1?", "predicted": 0.7, "actual": 0, "queued_at": "t"},
    ])

    # Claude invented "m_ghost"
    result = rf.process_lessons([_valid_lesson("m_ghost")])

    assert result["lessons_matched"] == 0
    assert result["lessons_orphaned"] == 1
    assert result["stubs_remaining_after"] == 1  # m1 untouched

    # failure_log.md not touched (no rows appended)
    log = open("references/failure_log.md").read() if os.path.exists("references/failure_log.md") else ""
    assert "m_ghost" not in log


def test_no_lessons_no_change(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m1", "question": "Q1?", "predicted": 0.7, "actual": 0, "queued_at": "t"},
    ])

    result = rf.process_lessons(None)

    assert result["lessons_received"] == 0
    assert result["stubs_remaining_after"] == 1


# ---------------------------------------------------------------------------
# Happy path — Task 14
# ---------------------------------------------------------------------------


def test_happy_path_runs_execute_per_prediction_then_notifies_then_deletes_marker(
    tmp_path, monkeypatch
):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)

    preds = [_valid_pred_row(), _valid_pred_row()]
    preds[1]["market_id"] = "m2"
    with open("state/run/preds.json", "w") as f:
        json.dump(preds, f)

    # Stub execute.execute_prediction
    exec_calls = []
    import execute as exec_mod
    monkeypatch.setattr(
        exec_mod, "execute_prediction",
        lambda p: exec_calls.append(p["market_id"]) or {"status": "PLACED", "market_id": p["market_id"]},
    )

    # Capture notify ordering
    order = []
    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "send_summary_from_state", lambda: order.append("summary") or True)
    monkeypatch.setattr(notify_mod, "send_daily_digest_if_due", lambda: order.append("daily") or True)

    rc = rf.main()
    assert rc == 0
    assert exec_calls == ["m1", "m2"]

    # summary fires while marker is still present; marker deleted *after*
    assert order.index("summary") < order.index("daily")
    assert not os.path.exists(MARKER)

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["state"] == "COMPLETED"
    assert report["predictions_processed"] == 2
    assert report["outcomes"]["PLACED"] == 2
    # Absence checks (from Round 2 fix)
    assert "push_result" not in report
    assert "commit_sha" not in report


def test_empty_preds_array_commits_and_deletes_marker(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    with open("state/run/preds.json", "w") as f:
        json.dump([], f)

    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "send_summary_from_state", lambda: True)
    monkeypatch.setattr(notify_mod, "send_daily_digest_if_due", lambda: True)

    rc = rf.main()
    assert rc == 0
    assert not os.path.exists(MARKER)

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["state"] == "COMPLETED"
    assert report["predictions_processed"] == 0
    assert report["outcomes"] == {"PLACED": 0, "BLOCKED": 0, "SKIPPED": 0}


def test_lessons_feed_happy_path_end_to_end(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m_loss", "question": "Q?", "predicted": 0.8, "actual": 0, "queued_at": "t"},
    ])
    with open("state/run/preds.json", "w") as f:
        json.dump([], f)
    with open("state/run/lessons.json", "w") as f:
        json.dump([_valid_lesson("m_loss")], f)

    import execute as exec_mod
    monkeypatch.setattr(exec_mod, "execute_prediction", lambda p: {"status": "PLACED"})
    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "send_summary_from_state", lambda: True)
    monkeypatch.setattr(notify_mod, "send_daily_digest_if_due", lambda: True)

    rc = rf.main()
    assert rc == 0

    # Failure row landed
    assert "We overweighted Reddit" in open("references/failure_log.md").read()
    # Pending cleared
    assert not os.path.exists("state/pending_postmortems.jsonl") or \
        open("state/pending_postmortems.jsonl").read().strip() == ""

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["postmortems"]["lessons_matched"] == 1


# ---------------------------------------------------------------------------
# Local-safety patches: dry-run, autostash, scrub isolation
# ---------------------------------------------------------------------------

def test_dry_run_does_not_execute_predictions_or_push(tmp_path, monkeypatch):
    work, remote = _setup_run_workspace(tmp_path, monkeypatch)

    preds = [_valid_pred_row()]
    with open("state/run/preds.json", "w") as f:
        json.dump(preds, f)

    import execute as exec_mod
    def boom(*a, **kw):
        raise AssertionError("execute_prediction called in dry-run")
    monkeypatch.setattr(exec_mod, "execute_prediction", boom)

    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "send_summary_from_state", lambda: True)
    monkeypatch.setattr(notify_mod, "send_daily_digest_if_due", lambda: True)

    monkeypatch.setattr("sys.argv", ["routine_finish.py", "--dry-run"])
    rc = rf.main()
    assert rc == 0

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report.get("dry_run") is True
    assert report["state"] == "COMPLETED"

    # Marker NOT deleted in dry-run
    assert os.path.exists(MARKER)

    # Nothing pushed — origin master count unchanged from _setup_run_workspace's push
    # (_setup_run_workspace pushes the marker, so origin has init + marker = 2)
    remote_count = subprocess.run(
        ["git", "--git-dir", str(remote), "rev-list", "--count", "master"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert int(remote_count) == 2  # init commit + marker commit, no finish commit


def test_dry_run_scrub_does_not_touch_working_tree(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)

    # Simulate developer's local work
    (work / "dashboard").mkdir()
    (work / "dashboard" / "data_loader.py").write_text("# dev work\n")
    (work / "execute.py").write_text("# also modified\n")
    subprocess.run(["git", "add", "dashboard/data_loader.py"], cwd=work, check=True)

    # Direct call — must not destroy files even if someone invokes wrong path
    summary = rf.scrub_working_tree(["state/", "references/failure_log.md"], dry_run=True)

    assert summary.get("dry_run") is True
    assert (work / "dashboard" / "data_loader.py").read_text() == "# dev work\n"
    assert (work / "execute.py").read_text() == "# also modified\n"


def test_commit_and_push_autostash_on_dirty_tree(tmp_path, monkeypatch):
    """pull --rebase --autostash in the retry path must not abort when
    there are worktree modifications outside the allowlist.

    NOTE: scrub_working_tree runs *before* the push and will restore
    README.md to its HEAD value — that's intentional.  The key guarantee
    is that commit_and_push succeeds (doesn't crash) even when the
    working tree is dirty when it's called.
    """
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)

    # Unstaged modification that would normally block pull --rebase without --autostash
    (work / "README.md").write_text("# dirty\n")

    # Put something worth committing into state so the commit path runs
    (work / "state" / "bankroll.json").write_text('{"bankroll": 1}')

    # Trigger rebase-retry by pre-pushing a rival commit
    import subprocess as sp
    rival = tmp_path / "rival"
    rival.mkdir()
    sp.run(["git", "clone", str(tmp_path / "remote.git"), str(rival)], check=True, capture_output=True)
    (rival / "rival.txt").write_text("r")
    sp.run(["git", "add", "rival.txt"], cwd=rival, check=True)
    sp.run(["git", "-c", "user.email=r@r", "-c", "user.name=r",
            "commit", "-m", "rival"], cwd=rival, check=True, capture_output=True)
    sp.run(["git", "push", "origin", "master"], cwd=rival, check=True, capture_output=True)

    result = rf.commit_and_push()

    # Should succeed via --autostash on the pull-rebase inside the retry branch
    assert result["committed"] is True
    assert result["pushed"] is True
    # scrub_working_tree restores non-allowlisted dirty files to HEAD — that's correct
    # behaviour. The important thing is the function didn't crash or return pushed=False.



def test_module_invocation_routine_finish_imports_cleanly(tmp_path):
    """CLOUD_PROMPT.md and SKILL.md mandate `python -m scripts.routine_finish`.
    Guards against anyone reverting prompts to `python scripts/routine_finish.py`
    direct-script form — only the -m form resolves `from scripts.postmortem_writer`
    imports cleanly."""
    import subprocess
    import sys as _sys

    repo_root = Path(__file__).resolve().parent.parent
    env = os.environ.copy()
    env["MANIFOLD_API_KEY"] = "fake"
    env.pop("POLYBOT_DISABLED", None)

    result = subprocess.run(
        [_sys.executable, "-m", "scripts.routine_finish", "--dry-run"],
        cwd=repo_root, env=env, capture_output=True, text=True, timeout=30,
    )
    assert "ModuleNotFoundError" not in result.stderr, f"-m crashed: {result.stderr}"
    assert "No module named" not in result.stderr, f"import broken: {result.stderr}"


def test_module_invocation_routine_start_imports_cleanly(tmp_path):
    """Same guard for routine_start."""
    import subprocess
    import sys as _sys

    repo_root = Path(__file__).resolve().parent.parent
    env = os.environ.copy()
    env["MANIFOLD_API_KEY"] = "fake"
    env.pop("POLYBOT_DISABLED", None)

    result = subprocess.run(
        [_sys.executable, "-m", "scripts.routine_start", "--dry-run"],
        cwd=repo_root, env=env, capture_output=True, text=True, timeout=30,
    )
    assert "ModuleNotFoundError" not in result.stderr, f"-m crashed: {result.stderr}"
    assert "No module named" not in result.stderr, f"import broken: {result.stderr}"


def test_dry_run_does_not_fire_real_notifications(tmp_path, monkeypatch):
    """Dry-run must not call real notify endpoints. NTFY_TOPIC may be set,
    and send_daily_digest_if_due consumes the daily marker."""
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)

    with open("state/run/preds.json", "w") as f:
        json.dump([], f)

    call_log = []
    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "send_summary_from_state",
                        lambda: call_log.append("summary") or True)
    monkeypatch.setattr(notify_mod, "send_daily_digest_if_due",
                        lambda: call_log.append("daily") or True)

    monkeypatch.setattr("sys.argv", ["routine_finish.py", "--dry-run"])
    rc = rf.main()
    assert rc == 0
    assert call_log == [], f"dry-run fired real notifications: {call_log}"

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["notifications"]["summary"] == "skipped_dry_run"
    assert report["notifications"]["daily"] == "skipped_dry_run"


# ─────────────────────────────────────────────────────────────────────
# Cloud-mode tests: in Anthropic Claude Code Routines workspace, origin
# is rewritten to a local proxy that denies pushes to master. commit_and_push
# must commit locally but skip the push — platform auto-pushes the session
# branch and a GH Action syncs master from there.
# ─────────────────────────────────────────────────────────────────────


def test_cloud_mode_commit_and_push_skips_push_returns_committed_flag(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setattr(rf, "_is_cloud_workspace", lambda: True)

    # Stage an allowlisted change so there's something to commit
    (work / "state").mkdir(exist_ok=True)
    (work / "state" / "bankroll.json").write_text('{"net":1234}')

    # Capture origin's master ref before commit_and_push runs
    origin_before = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=remote, check=True,
        capture_output=True, text=True,
    ).stdout.strip()

    result = rf.commit_and_push()

    assert result["committed"] is True
    assert result["pushed"] is False
    assert result.get("cloud_mode") is True

    # A real local commit was made
    log = subprocess.run(
        ["git", "log", "--oneline", "-2"], cwd=work, check=True,
        capture_output=True, text=True,
    ).stdout
    assert "routine run" in log

    # Origin master did NOT advance (push was skipped in cloud mode)
    origin_after = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=remote, check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    assert origin_after == origin_before


def test_cloud_mode_commit_and_push_empty_diff_returns_noop(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setattr(rf, "_is_cloud_workspace", lambda: True)

    # No allowlisted changes → nothing to commit
    result = rf.commit_and_push()

    assert result["committed"] is False
    assert result["pushed"] is False
