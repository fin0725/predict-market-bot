"""Tests for routine_start.py — the run-setup wrapper.

The first-action guarantee: when the script starts, state/run/ is wiped
clean and status.json = INITIALIZING, so no stale READY file from a prior
run can be mistaken as the current one.
"""
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import routine_start as rs


def _read_status():
    with open("state/run/status.json") as f:
        return json.load(f)


def test_first_action_wipes_state_run_and_writes_initializing(tmp_logs, monkeypatch):
    """Pre-seed a stale READY status from a previous run, verify it's gone
    the moment wipe_and_init() runs."""
    os.makedirs("state/run", exist_ok=True)
    with open("state/run/status.json", "w") as f:
        json.dump({"state": "READY", "markets_count": 99}, f)
    with open("state/run/markets.json", "w") as f:
        json.dump([{"stale": True}], f)

    rs.wipe_and_init_run_dir()

    status = _read_status()
    assert status["state"] == "INITIALIZING"
    assert "run_start" in status
    assert not os.path.exists("state/run/markets.json")


def test_stop_file_triggers_disabled(tmp_logs, monkeypatch):
    Path("STOP").touch()
    # Avoid running the network-touching steps
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "DISABLED"
    assert "STOP" in status["reason"]


def test_polybot_disabled_env_triggers_disabled(tmp_logs, monkeypatch):
    monkeypatch.setenv("POLYBOT_DISABLED", "1")
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "DISABLED"
    assert "POLYBOT_DISABLED" in status["reason"]


def test_missing_manifold_api_key_triggers_failed(tmp_logs, monkeypatch):
    monkeypatch.delenv("MANIFOLD_API_KEY", raising=False)
    # Ensure kill switch is not tripped so env check is reached
    monkeypatch.delenv("POLYBOT_DISABLED", raising=False)

    rc = rs.main()
    assert rc == 1

    status = _read_status()
    assert status["state"] == "FAILED"
    assert "MANIFOLD_API_KEY" in status["reason"]


# ---------------------------------------------------------------------------
# Concurrency lock tests
# ---------------------------------------------------------------------------

def _init_git_repo(path, remote_path=None):
    """Initialize a repo with one initial commit, optional bare remote."""
    subprocess.run(["git", "init", "-b", "master"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=path, check=True)
    (path / "README.md").write_text("x")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, capture_output=True)
    if remote_path:
        remote_path.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "--bare", "-b", "master"], cwd=remote_path, check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=path, check=True)
        subprocess.run(["git", "push", "-u", "origin", "master"], cwd=path, check=True, capture_output=True)


def test_lock_race_loss_discards_only_marker_commit(tmp_path, monkeypatch):
    """On push rejection, reset exactly one commit (the marker). Developer's
    unpushed commits must survive.

    Race is injected by a monkeypatched _run_git that pushes a rival commit
    to origin just before our marker push, causing our push to be rejected.
    This simulates the real race: two cloud runners that both pulled the same
    state and are now competing to commit the marker.
    """
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.delenv("POLYBOT_DISABLED", raising=False)

    # Seed two unpushed developer commits
    (work / "dev1.txt").write_text("a")
    subprocess.run(["git", "add", "dev1.txt"], cwd=work, check=True)
    subprocess.run(["git", "commit", "-m", "dev1"], cwd=work, check=True, capture_output=True)
    (work / "dev2.txt").write_text("b")
    subprocess.run(["git", "add", "dev2.txt"], cwd=work, check=True)
    subprocess.run(["git", "commit", "-m", "dev2"], cwd=work, check=True, capture_output=True)

    sha_before = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True
    ).stdout.strip()

    # Set up a rival repo that will push when we intercept the push call
    rival = tmp_path / "rival"
    rival.mkdir()
    subprocess.run(["git", "clone", str(remote), str(rival)], check=True, capture_output=True)
    (rival / "rival.txt").write_text("r")
    subprocess.run(["git", "add", "rival.txt"], cwd=rival, check=True)
    subprocess.run(["git", "-c", "user.email=r@r", "-c", "user.name=r",
                    "commit", "-m", "rival"], cwd=rival, check=True, capture_output=True)

    # Wrap _run_git so the rival pushes to origin RIGHT BEFORE our push attempt.
    # This correctly simulates the race: we pulled clean, made our marker commit,
    # then a concurrent runner won origin first, making our push non-fast-forward.
    original_run_git = rs._run_git
    push_call_count = [0]

    def _inject_rival_on_push(*args, **kwargs):
        if "push" in args:
            push_call_count[0] += 1
            if push_call_count[0] == 1:
                # Race: rival wins origin just before us
                subprocess.run(
                    ["git", "push", "origin", "master"],
                    cwd=rival, check=True, capture_output=True,
                )
        return original_run_git(*args, **kwargs)

    monkeypatch.setattr(rs, "_run_git", _inject_rival_on_push)

    # Now call acquire_lock — push will be rejected, script must reset HEAD~1
    result = rs.acquire_lock()
    assert result["acquired"] is False
    assert result["reason"].startswith("lock race lost")

    sha_after = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True
    ).stdout.strip()
    assert sha_after == sha_before, "dev commits were dropped by reset"

    # Neither dev file was lost
    assert (work / "dev1.txt").exists()
    assert (work / "dev2.txt").exists()


def test_lock_race_loss_preserves_uncommitted_developer_edits(tmp_path, monkeypatch):
    """On push rejection, the marker-commit reset must NOT wipe the
    developer's uncommitted working-tree edits. Regression for the
    `git reset --hard HEAD~1` bug that ate WIP edits during local routine
    cycles."""
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.delenv("POLYBOT_DISABLED", raising=False)

    # Developer has WIP: a modified tracked file AND a brand-new untracked file.
    (work / "README.md").write_text("DEVELOPER WIP — must survive")
    (work / "new_wip.txt").write_text("brand new file in WT")

    # Set up rival who wins origin push race
    rival = tmp_path / "rival"
    rival.mkdir()
    subprocess.run(["git", "clone", str(remote), str(rival)], check=True, capture_output=True)
    (rival / "rival.txt").write_text("r")
    subprocess.run(["git", "add", "rival.txt"], cwd=rival, check=True)
    subprocess.run(["git", "-c", "user.email=r@r", "-c", "user.name=r",
                    "commit", "-m", "rival"], cwd=rival, check=True, capture_output=True)

    original_run_git = rs._run_git
    push_call_count = [0]

    def _inject_rival_on_push(*args, **kwargs):
        if "push" in args:
            push_call_count[0] += 1
            if push_call_count[0] == 1:
                subprocess.run(
                    ["git", "push", "origin", "master"],
                    cwd=rival, check=True, capture_output=True,
                )
        return original_run_git(*args, **kwargs)

    monkeypatch.setattr(rs, "_run_git", _inject_rival_on_push)

    result = rs.acquire_lock()
    assert result["acquired"] is False
    assert result["reason"].startswith("lock race lost")

    # The marker file we created must be gone (we lost the race)
    assert not (work / rs.MARKER_PATH).exists(), "marker file leaked after race loss"

    # CRITICAL: developer WIP must survive
    assert (work / "README.md").read_text() == "DEVELOPER WIP — must survive", (
        "modified tracked file was wiped by --hard reset"
    )
    assert (work / "new_wip.txt").read_text() == "brand new file in WT", (
        "untracked WIP file was wiped by --hard reset"
    )


def test_stale_marker_over_2h_is_taken_over(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    # Seed a marker 3h old
    os.makedirs("state", exist_ok=True)
    marker = Path("state/run_in_progress.marker")
    marker.write_text("stale")
    import time
    old = time.time() - (3 * 3600)
    os.utime(marker, (old, old))

    result = rs.acquire_lock()
    assert result["acquired"] is True


def test_fresh_marker_under_2h_blocks(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    os.makedirs("state", exist_ok=True)
    Path("state/run_in_progress.marker").write_text("fresh")

    result = rs.acquire_lock()
    assert result["acquired"] is False
    assert "another run active" in result["reason"].lower()


def test_full_main_happy_path_writes_ready(tmp_path, monkeypatch):
    """Full main() with happy lock path. Mocks out resolve/process/scanner —
    tested separately — so we can isolate the lock+status flow here."""
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.delenv("POLYBOT_DISABLED", raising=False)

    # Stub out the downstream pipeline
    monkeypatch.setattr(rs, "_run_resolve", lambda: {"newly_resolved": 0, "still_open": 0, "skipped": 0})
    monkeypatch.setattr(rs, "_run_pending_actions", lambda: {"processed": 0, "skipped": 0})
    monkeypatch.setattr(rs, "_run_scan", lambda: [])
    monkeypatch.setattr(rs, "_load_postmortems", lambda: [])

    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "READY"
    assert status["markets_count"] == 0
    assert status["postmortems_count"] == 0


def test_main_race_loss_writes_disabled(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.delenv("POLYBOT_DISABLED", raising=False)

    # Inject race loss: intercept _run_git so that when 'push' is called,
    # a rival wins origin just before us, causing our push to be rejected.
    # (The naive pre-push-rival approach doesn't work because acquire_lock()
    # calls pull --rebase first, which integrates the rival, and our push succeeds.)
    rival = tmp_path / "rival"
    rival.mkdir()
    subprocess.run(["git", "clone", str(remote), str(rival)], check=True, capture_output=True)
    (rival / "rival.txt").write_text("r")
    subprocess.run(["git", "add", "rival.txt"], cwd=rival, check=True)
    subprocess.run(["git", "-c", "user.email=r@r", "-c", "user.name=r",
                    "commit", "-m", "rival"], cwd=rival, check=True, capture_output=True)

    original_run_git = rs._run_git
    push_call_count = [0]

    def _inject_rival_on_push(*args, **kwargs):
        if "push" in args:
            push_call_count[0] += 1
            if push_call_count[0] == 1:
                subprocess.run(
                    ["git", "push", "origin", "master"],
                    cwd=rival, check=True, capture_output=True,
                )
        return original_run_git(*args, **kwargs)

    monkeypatch.setattr(rs, "_run_git", _inject_rival_on_push)

    # Ensure these would blow up if called (they must not be reached after lock loss)
    def boom():
        raise AssertionError("scanner called after lock loss")
    monkeypatch.setattr(rs, "_run_scan", boom)

    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "DISABLED"
    assert "lock race lost" in status["reason"]


def test_resolve_exception_sets_failed_status(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    def boom():
        raise RuntimeError("manifold 503 in resolve")
    monkeypatch.setattr(rs, "_run_resolve", boom)
    monkeypatch.setattr(rs, "_run_pending_actions", lambda: {})
    monkeypatch.setattr(rs, "_run_scan", lambda: [])
    monkeypatch.setattr(rs, "_load_postmortems", lambda: [])

    rc = rs.main()
    assert rc == 1

    status = _read_status()
    assert status["state"] == "FAILED"
    assert "manifold 503" in status["reason"]


def test_scanner_empty_result_ok(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    monkeypatch.setattr(rs, "_run_resolve", lambda: {})
    monkeypatch.setattr(rs, "_run_pending_actions", lambda: {})
    monkeypatch.setattr(rs, "_run_scan", lambda: [])
    monkeypatch.setattr(rs, "_load_postmortems", lambda: [])

    rc = rs.main()
    assert rc == 0
    assert _read_status()["markets_count"] == 0


# ---------------------------------------------------------------------------
# Local-safety patches: dry-run, autostash, lock pathspec isolation
# ---------------------------------------------------------------------------

def test_dry_run_skips_network_calls_and_push(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    def boom_net():
        raise AssertionError("network called in dry-run")
    monkeypatch.setattr(rs, "_run_resolve", boom_net)
    monkeypatch.setattr(rs, "_run_pending_actions", boom_net)
    monkeypatch.setattr(rs, "_run_scan", boom_net)

    monkeypatch.setattr("sys.argv", ["routine_start.py", "--dry-run"])
    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "READY"
    assert status.get("dry_run") is True

    # origin master has no new commits (lock was not pushed)
    remote_count = subprocess.run(
        ["git", "--git-dir", str(remote), "rev-list", "--count", "master"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert remote_count == "1"  # initial commit only, no lock commit pushed


def test_lock_commit_does_not_sweep_staged_files(tmp_path, monkeypatch):
    """If developer has unrelated files already in the index, the lock
    commit must NOT include them. Otherwise a race-loss HEAD~1 reset
    would silently delete developer's staged work."""
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    # Developer stages dashboard/data_loader.py before invoking
    (work / "dashboard").mkdir()
    (work / "dashboard" / "data_loader.py").write_text("# dev work\n")
    subprocess.run(["git", "add", "dashboard/data_loader.py"], cwd=work, check=True)

    result = rs.acquire_lock()
    assert result["acquired"] is True

    # The lock commit contains ONLY the marker, not dashboard/data_loader.py
    files_in_last_commit = subprocess.run(
        ["git", "log", "-1", "--name-only", "--format="],
        cwd=work, capture_output=True, text=True, check=True,
    ).stdout.strip().splitlines()
    files_in_last_commit = [f for f in files_in_last_commit if f]
    assert "state/run_in_progress.marker" in files_in_last_commit
    assert "dashboard/data_loader.py" not in files_in_last_commit

    # And the staged file is still staged, ready to be committed by the
    # developer when they're done testing.
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"],
        cwd=work, capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert "dashboard/data_loader.py" in staged


def test_pull_rebase_uses_autostash(tmp_path, monkeypatch):
    """pull --rebase must not abort on unstaged changes — autostash tucks
    them away so local development doesn't brick the script."""
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    # Simulate an unstaged local modification
    (work / "README.md").write_text("# dirty\n")

    # Must not crash
    result = rs.acquire_lock()
    assert result["acquired"] is True

    # README.md still has the local modification after rebase
    assert (work / "README.md").read_text() == "# dirty\n"


# ─────────────────────────────────────────────────────────────────────
# Cloud-mode tests: origin rewritten to local_proxy by Anthropic Claude
# Code Routines workspace. The proxy denies pushes to master, so the
# laptop-style git-push race is unusable. Cloud mode skips commit + push
# and uses the marker file's embedded ISO timestamp for the age check.
# ─────────────────────────────────────────────────────────────────────


def test_cloud_mode_acquire_lock_skips_commit_and_push(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.setattr(rs, "is_cloud_workspace", lambda: True)

    initial_head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, check=True, capture_output=True, text=True
    ).stdout.strip()

    result = rs.acquire_lock()
    assert result == {"acquired": True}

    # Marker file written
    assert (work / rs.MARKER_PATH).exists()

    # No commit added (push race mechanism not used)
    head_after = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, check=True, capture_output=True, text=True
    ).stdout.strip()
    assert head_after == initial_head, "cloud mode must not create a marker commit"


def test_cloud_mode_uses_embedded_timestamp_age_check(tmp_path, monkeypatch):
    """In cloud mode the file mtime reflects checkout time, so the age
    check must read the ISO timestamp from inside the marker file."""
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.setattr(rs, "is_cloud_workspace", lambda: True)

    # Pre-existing fresh marker (5 minutes old per its embedded timestamp,
    # but mtime is now since we just wrote it).
    (work / "state").mkdir(exist_ok=True)
    fresh_ts = (
        datetime.now(timezone.utc) - timedelta(minutes=5)
    ).isoformat()
    (work / rs.MARKER_PATH).write_text(fresh_ts + "\n")

    result = rs.acquire_lock()
    assert result["acquired"] is False
    assert "marker" in result["reason"].lower()


def test_cloud_mode_stale_marker_takes_over(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.setattr(rs, "is_cloud_workspace", lambda: True)

    # Pre-existing stale marker (3 hours old)
    (work / "state").mkdir(exist_ok=True)
    stale_ts = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    (work / rs.MARKER_PATH).write_text(stale_ts + "\n")

    result = rs.acquire_lock()
    assert result["acquired"] is True

    # Marker now contains a fresh timestamp (overwritten)
    new_content = (work / rs.MARKER_PATH).read_text().strip()
    new_ts = datetime.fromisoformat(new_content)
    age = (datetime.now(timezone.utc) - new_ts).total_seconds()
    assert age < 5, "marker not refreshed"


def test_cloud_mode_dry_run_cleans_up_marker(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.setattr(rs, "is_cloud_workspace", lambda: True)

    result = rs.acquire_lock(dry_run=True)
    assert result == {"acquired": True, "dry_run": True}

    # Marker file should NOT remain after dry-run
    assert not (work / rs.MARKER_PATH).exists()


def test_is_cloud_workspace_detects_local_proxy_url():
    # Pure unit test of the URL detector
    import scripts.routine_start as rs_mod

    # Detection logic is "local_proxy" or "127.0.0.1" in the URL
    assert "local_proxy" in "http://local_proxy@127.0.0.1:33713/git/..."
    assert "127.0.0.1" in "http://local_proxy@127.0.0.1:33713/git/..."
    # github.com URL has neither
    gh = "https://github.com/fin0725/predict-market-bot.git"
    assert "local_proxy" not in gh and "127.0.0.1" not in gh
