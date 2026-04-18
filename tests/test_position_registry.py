"""Tests for active-position tracking and duplicate prevention."""
import json
from datetime import datetime, timezone, timedelta

import pytest
from freezegun import freeze_time

from position_registry import (
    load_active_positions,
    add_position,
    remove_position,
    is_held,
    cooldown_active,
    REGISTRY_PATH,
    COOLDOWN_LOG_PATH,
    COOLDOWN_HOURS,
)


def test_load_returns_empty_when_no_file(tmp_logs):
    assert load_active_positions() == {}


def test_add_then_load(tmp_logs):
    add_position(
        market_id="m1",
        question="Q?",
        side="YES",
        entry_price=0.49,
        size=250,
        p_model_at_entry=0.67,
        expires_at="2026-12-31T00:00:00Z",
    )
    positions = load_active_positions()
    assert "m1" in positions
    assert positions["m1"]["size"] == 250
    assert positions["m1"]["side"] == "YES"


def test_is_held_true_when_present(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    assert is_held("m1") is True
    assert is_held("m_other") is False


def test_remove_drops_position(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    remove_position("m1", reason="resolved")
    assert is_held("m1") is False


def test_remove_writes_cooldown_entry(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    remove_position("m1", reason="resolved")

    with open(COOLDOWN_LOG_PATH) as f:
        data = json.load(f)
    assert "m1" in data


@freeze_time("2026-04-17 10:00:00")
def test_cooldown_active_immediately_after_remove(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    remove_position("m1", reason="resolved")
    assert cooldown_active("m1") is True


def test_cooldown_expires_after_window(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    with freeze_time("2026-04-17 10:00:00"):
        remove_position("m1", reason="resolved")
    # Move clock past cooldown
    with freeze_time(f"2026-04-18 11:00:00"):
        assert cooldown_active("m1") is False


def test_remove_decrements_bankroll_exposure(tmp_logs):
    """Regression for 2026-04-18 anomaly: manual close left exposure stale
    at M$494.91 which blocked the WTI oil trade."""
    import bankroll

    state = bankroll.load_state()
    state["current_exposure"] = 300.0
    bankroll.save_state(state)

    add_position(
        market_id="m1", question="Q?", side="NO",
        entry_price=0.5, size=120.0, p_model_at_entry=0.3,
        expires_at="",
    )
    remove_position("m1", reason="manual_close")

    state_after = bankroll.load_state()
    assert state_after["current_exposure"] == pytest.approx(180.0)


def test_remove_exposure_never_negative(tmp_logs):
    """Belt-and-suspenders: decrement must clamp at zero if state drifted."""
    import bankroll

    state = bankroll.load_state()
    state["current_exposure"] = 10.0
    bankroll.save_state(state)

    add_position(
        market_id="m1", question="Q?", side="NO",
        entry_price=0.5, size=100.0, p_model_at_entry=0.3,
        expires_at="",
    )
    remove_position("m1", reason="manual_close")

    assert bankroll.load_state()["current_exposure"] == 0.0


def test_remove_missing_position_is_noop_for_exposure(tmp_logs):
    """Removing a non-existent market_id must NOT touch exposure."""
    import bankroll

    state = bankroll.load_state()
    state["current_exposure"] = 200.0
    bankroll.save_state(state)

    assert remove_position("missing_id", reason="manual_close") is None
    assert bankroll.load_state()["current_exposure"] == 200.0


def test_atomic_write_uses_temp_file(tmp_logs, monkeypatch):
    """Verify the registry uses temp+rename for safe writes."""
    seen_paths = []
    real_replace = __import__("os").replace

    def spy(src, dst):
        seen_paths.append((src, dst))
        return real_replace(src, dst)

    monkeypatch.setattr("position_registry.os.replace", spy)
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    assert len(seen_paths) == 1
    src, dst = seen_paths[0]
    assert src.endswith(".tmp")
    assert dst == REGISTRY_PATH
