"""Tests for bankroll state."""
import json

from freezegun import freeze_time

from bankroll import (
    load_state,
    save_state,
    reset_daily_loss_if_new_day,
    record_loss,
    record_win,
    BANKROLL_PATH,
    DEFAULT_STATE,
)


def test_load_returns_default_when_missing(tmp_logs):
    state = load_state()
    assert state["bankroll"] == DEFAULT_STATE["bankroll"]
    assert state["peak_bankroll"] == DEFAULT_STATE["bankroll"]


def test_save_and_load_roundtrip(tmp_logs):
    state = load_state()
    state["bankroll"] = 12345.67
    save_state(state)

    state2 = load_state()
    assert state2["bankroll"] == 12345.67


@freeze_time("2026-04-17")
def test_reset_daily_loss_resets_when_new_day(tmp_logs):
    state = load_state()
    state["daily_loss"] = 200.0
    state["last_reset_date"] = "2026-04-15"
    save_state(state)

    state = reset_daily_loss_if_new_day(load_state())
    assert state["daily_loss"] == 0.0
    assert state["last_reset_date"] == "2026-04-17"


@freeze_time("2026-04-17")
def test_reset_daily_loss_noop_same_day(tmp_logs):
    state = load_state()
    state["daily_loss"] = 200.0
    state["last_reset_date"] = "2026-04-17"
    save_state(state)

    state = reset_daily_loss_if_new_day(load_state())
    assert state["daily_loss"] == 200.0


def test_record_loss_decrements_bankroll_and_increments_daily(tmp_logs):
    state = load_state()
    state = record_loss(state, amount=150.0)
    assert state["bankroll"] == DEFAULT_STATE["bankroll"] - 150.0
    assert state["daily_loss"] == 150.0


def test_record_win_increments_bankroll_and_updates_peak(tmp_logs):
    state = load_state()
    state = record_win(state, profit=300.0)
    assert state["bankroll"] == DEFAULT_STATE["bankroll"] + 300.0
    assert state["peak_bankroll"] == state["bankroll"]
