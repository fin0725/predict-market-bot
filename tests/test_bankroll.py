"""Tests for bankroll state."""
import json

from freezegun import freeze_time

from bankroll import (
    load_state,
    save_state,
    reset_daily_loss_if_new_day,
    record_loss,
    record_win,
    sync_bankroll_from_manifold,
    BANKROLL_PATH,
    DEFAULT_STATE,
)


class _FakeBalanceClient:
    """Minimal stub exposing only get_balance, optionally raising."""
    def __init__(self, balance=None, raises=None):
        self._balance = balance
        self._raises = raises

    def get_balance(self):
        if self._raises:
            raise self._raises
        return self._balance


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


def test_sync_noop_when_balance_matches(tmp_logs):
    save_state({"bankroll": 1000.0, "peak_bankroll": 1000.0,
                "daily_loss": 0.0, "last_reset_date": "2026-05-13",
                "current_exposure": 50.0})
    result = sync_bankroll_from_manifold(_FakeBalanceClient(balance=1000.0))
    state = load_state()
    assert state["bankroll"] == 1000.0
    assert state["peak_bankroll"] == 1000.0
    assert result["synced"] is True
    assert result["delta"] == 0.0
    assert result["previous_bankroll"] == 1000.0
    assert result["new_bankroll"] == 1000.0


def test_sync_updates_bankroll_when_manifold_higher(tmp_logs):
    save_state({"bankroll": 996.06, "peak_bankroll": 1105.0,
                "daily_loss": 0.0, "last_reset_date": "2026-05-13",
                "current_exposure": 106.2})
    result = sync_bankroll_from_manifold(_FakeBalanceClient(balance=1159.0))
    state = load_state()
    assert state["bankroll"] == 1159.0
    assert state["peak_bankroll"] == 1159.0
    assert result["delta"] == round(1159.0 - 996.06, 4)
    assert result["peak_bumped"] is True


def test_sync_updates_bankroll_when_manifold_lower(tmp_logs):
    save_state({"bankroll": 1100.0, "peak_bankroll": 1100.0,
                "daily_loss": 0.0, "last_reset_date": "2026-05-13",
                "current_exposure": 0.0})
    result = sync_bankroll_from_manifold(_FakeBalanceClient(balance=1050.0))
    state = load_state()
    assert state["bankroll"] == 1050.0
    assert state["peak_bankroll"] == 1100.0  # peak only goes up
    assert result["delta"] == -50.0
    assert result["peak_bumped"] is False


def test_sync_swallows_api_failure_and_leaves_state_untouched(tmp_logs):
    save_state({"bankroll": 996.06, "peak_bankroll": 1105.0,
                "daily_loss": 0.0, "last_reset_date": "2026-05-13",
                "current_exposure": 106.2})
    result = sync_bankroll_from_manifold(
        _FakeBalanceClient(raises=RuntimeError("boom"))
    )
    state = load_state()
    assert state["bankroll"] == 996.06
    assert state["peak_bankroll"] == 1105.0
    assert result["synced"] is False
    assert "boom" in result["error"]


def test_sync_swallows_nonsense_balance(tmp_logs):
    """Manifold returning 0.0 or negative is treated as an API failure, not truth."""
    save_state({"bankroll": 996.06, "peak_bankroll": 1105.0,
                "daily_loss": 0.0, "last_reset_date": "2026-05-13",
                "current_exposure": 106.2})
    result = sync_bankroll_from_manifold(_FakeBalanceClient(balance=0.0))
    state = load_state()
    assert state["bankroll"] == 996.06  # untouched
    assert result["synced"] is False
    assert "implausible" in result["error"].lower()
