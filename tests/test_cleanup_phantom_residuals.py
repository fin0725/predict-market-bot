"""Tests for scripts/cleanup_phantom_residuals."""
from scripts.cleanup_phantom_residuals import aggregate_net_shares, classify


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
