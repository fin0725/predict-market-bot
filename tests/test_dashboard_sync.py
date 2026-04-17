"""Tests for dashboard.sync — the git-pull loop that keeps the local dashboard
in sync with cloud Routine commits."""
import subprocess
from unittest.mock import patch

import pytest

from dashboard import sync


@pytest.fixture(autouse=True)
def reset_sync_state():
    sync._reset_state_for_tests()
    yield
    sync._reset_state_for_tests()


def _fake_run(returncode, stdout="", stderr=""):
    def runner(cmd, *args, **kwargs):
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)
    return runner


def test_pull_once_no_remote_configured(tmp_logs):
    """If git has no remote, pull_once returns a 'no_remote' status without running pull."""
    def runner(cmd, *args, **kwargs):
        if cmd[:2] == ["git", "remote"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise AssertionError(f"Should not call {cmd} when no remote")
    with patch("subprocess.run", side_effect=runner):
        result = sync.pull_once()
    assert result["status"] == "no_remote"
    assert sync.get_last_sync()["status"] == "no_remote"


def test_pull_once_success(tmp_logs):
    calls = []

    def runner(cmd, *args, **kwargs):
        calls.append(cmd)
        if cmd[:2] == ["git", "remote"]:
            return subprocess.CompletedProcess(cmd, 0, "origin\n", "")
        if cmd[:2] == ["git", "pull"]:
            return subprocess.CompletedProcess(cmd, 0, "Already up to date.\n", "")
        raise AssertionError(cmd)

    with patch("subprocess.run", side_effect=runner):
        result = sync.pull_once()

    assert result["status"] == "ok"
    last = sync.get_last_sync()
    assert last["status"] == "ok"
    assert last["at"] is not None
    # The pull command was invoked with --ff-only
    pull_call = next(c for c in calls if c[:2] == ["git", "pull"])
    assert "--ff-only" in pull_call


def test_pull_once_failure_captures_stderr(tmp_logs):
    def runner(cmd, *args, **kwargs):
        if cmd[:2] == ["git", "remote"]:
            return subprocess.CompletedProcess(cmd, 0, "origin\n", "")
        if cmd[:2] == ["git", "pull"]:
            return subprocess.CompletedProcess(
                cmd, 128, "", "fatal: couldn't find remote ref master\n"
            )
        raise AssertionError(cmd)

    with patch("subprocess.run", side_effect=runner):
        result = sync.pull_once()

    assert result["status"] == "error"
    assert "couldn't find remote" in result["message"]
    last = sync.get_last_sync()
    assert last["status"] == "error"
    assert "couldn't find remote" in last["message"]


def test_get_last_sync_initial_state():
    """Before any pull attempt, status is 'never' and at is None."""
    last = sync.get_last_sync()
    assert last["status"] == "never"
    assert last["at"] is None
