"""Tests for routine_start.py — the run-setup wrapper.

The first-action guarantee: when the script starts, state/run/ is wiped
clean and status.json = INITIALIZING, so no stale READY file from a prior
run can be mistaken as the current one.
"""
import json
import os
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
