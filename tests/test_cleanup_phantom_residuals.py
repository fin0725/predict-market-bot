"""Tests for scripts/cleanup_phantom_residuals."""
import json

from scripts.cleanup_phantom_residuals import (
    aggregate_net_shares,
    classify,
    _append_cleanup_trade,
    _reconcile_bankroll,
)


def test_aggregate_sums_signed_shares_per_outcome():
    bets = [
        {"contractId": "m1", "outcome": "YES", "shares": 100.0},
        {"contractId": "m1", "outcome": "YES", "shares": 50.0},
        {"contractId": "m1", "outcome": "YES", "shares": -30.0},  # partial sell
        {"contractId": "m1", "outcome": "NO",  "shares": 20.0},
        {"contractId": "m2", "outcome": "NO",  "shares": 42.0},
    ]
    net = aggregate_net_shares(bets)
    assert net[("m1", "YES")] == 120.0
    assert net[("m1", "NO")] == 20.0
    assert net[("m2", "NO")] == 42.0


def test_aggregate_drops_zeroed_out_holdings():
    bets = [
        {"contractId": "m1", "outcome": "YES", "shares": 100.0},
        {"contractId": "m1", "outcome": "YES", "shares": -100.0},
    ]
    assert ("m1", "YES") not in aggregate_net_shares(bets)


def test_aggregate_ignores_malformed_bets():
    bets = [
        {"outcome": "YES", "shares": 10.0},  # missing contractId
        {"contractId": "m1", "shares": 10.0},  # missing outcome
        {"contractId": "m1", "outcome": "YES"},  # missing shares
        {"contractId": "m1", "outcome": "MAYBE", "shares": 10.0},  # bad outcome
    ]
    assert aggregate_net_shares(bets) == {}


def test_classify_separates_tracked_from_orphan():
    net = {
        ("m1", "NO"):  90.0,   # matches active → tracked
        ("m2", "YES"): 50.0,   # not in active → orphan
        ("m3", "YES"): 30.0,   # market tracked but WRONG SIDE → orphan
    }
    active = {
        "m1": {"side": "NO",  "question": "Q1"},
        "m3": {"side": "NO",  "question": "Q3"},
    }
    tracked, orphan = classify(net, active)
    assert [t["market_id"] for t in tracked] == ["m1"]
    assert sorted(o["market_id"] for o in orphan) == ["m2", "m3"]
    m3 = next(o for o in orphan if o["market_id"] == "m3")
    assert m3["side"] == "YES"  # the wrong-side holding, not the tracked NO


def test_classify_ignores_non_positive_shares():
    net = {("m1", "YES"): -5.0, ("m2", "YES"): 0.0}
    tracked, orphan = classify(net, {})
    assert tracked == []
    assert orphan == []


def test_append_cleanup_trade_writes_row_to_current_month(tmp_logs):
    from scripts.log_paths import trades_path

    _append_cleanup_trade({
        "status": "CLEANUP_SELL",
        "market_id": "mX",
        "question": "Q",
        "side": "YES",
        "shares_sold": 100.0,
        "proceeds": 55.5,
        "reason": "phantom_residual_cleanup",
        "logged_at": "2026-04-22T00:30:00+00:00",
    })
    with open(trades_path(), "r", encoding="utf-8") as f:
        row = json.loads(f.readline())
    assert row["status"] == "CLEANUP_SELL"
    assert row["market_id"] == "mX"
    assert row["proceeds"] == 55.5


def test_reconcile_bankroll_rewrites_net_worth_from_live_cash(tmp_logs):
    """Post-mutation reconciliation: bankroll = live_cash + sum(active sizes).
    Regression for the 2026-04-22 dashboard-drift incident where phantom sells
    moved real cash on Manifold but never touched bankroll.json."""
    import bankroll
    import position_registry

    bankroll.save_state({
        "bankroll": 9999.0, "peak_bankroll": 9999.0,
        "daily_loss": 0.0, "last_reset_date": "", "current_exposure": 9999.0,
    })
    position_registry._atomic_write_json(
        "state/active_positions.json",
        {
            "mA": {"market_id": "mA", "side": "YES", "size": 100.0, "question": "A"},
            "mB": {"market_id": "mB", "side": "NO",  "size":  50.0, "question": "B"},
        },
    )

    class FakeClient:
        def get_balance(self):
            return 200.0

    summary = _reconcile_bankroll(FakeClient())
    assert summary == {"cash": 200.0, "exposure": 150.0, "net_worth": 350.0}

    state = bankroll.load_state()
    assert state["bankroll"] == 350.0
    assert state["current_exposure"] == 150.0
    assert state["peak_bankroll"] == 9999.0  # peak preserved


def test_reconcile_bankroll_raises_peak_when_net_worth_is_new_high(tmp_logs):
    import bankroll
    import position_registry

    bankroll.save_state({
        "bankroll": 100.0, "peak_bankroll": 100.0,
        "daily_loss": 0.0, "last_reset_date": "", "current_exposure": 0.0,
    })
    position_registry._atomic_write_json(
        "state/active_positions.json",
        {"m1": {"market_id": "m1", "side": "YES", "size": 400.0, "question": "Q"}},
    )

    class FakeClient:
        def get_balance(self):
            return 300.0

    _reconcile_bankroll(FakeClient())
    state = bankroll.load_state()
    assert state["bankroll"] == 700.0
    assert state["peak_bankroll"] == 700.0
