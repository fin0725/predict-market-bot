"""Regression tests for scripts.validate_risk, especially NO-side sizing.

Originally validate_risk computed Kelly size and EV with raw (p_model, p_market)
regardless of trade side — which meant NO bets with real edge systematically
flunked the EV gate. The cloud routine on 2026-04-17 discovered this in
production by hitting RISK_CHECK_FAILED repeatedly on the Virginia Redistricting
market (p_model=0.63, p_market=0.89, side=NO) before patching the sizing to
flip probabilities for NO.

These tests lock in the corrected semantics and would fail under the old code.
"""
import pytest

from scripts.validate_risk import (
    BANKROLL,
    TradeProposal,
    check_trade,
    position_size,
)


def _proposal(**overrides) -> TradeProposal:
    defaults = dict(
        market_id="m1",
        question="Q?",
        p_model=0.70,
        p_market=0.50,
        side="YES",
        bankroll=1000.0,
        open_positions=0,
        daily_loss=0.0,
        current_exposure=0.0,
        peak_bankroll=1000.0,
    )
    defaults.update(overrides)
    return TradeProposal(**defaults)


# ─── Kelly sizing ────────────────────────────────────────────────────────

def test_yes_kelly_positive_when_model_above_market():
    """YES with p_model > p_market should size positively."""
    _, rec = position_size(0.70, 0.50, 1000.0)
    assert rec > 0


def test_no_kelly_via_flip_matches_yes_with_flipped_probs():
    """NO Kelly = (p_market - p_model) / p_market; equivalent to YES Kelly
    with 1-p_model, 1-p_market."""
    p_no_win  = 1 - 0.30   # 0.70
    pm_no_win = 1 - 0.50   # 0.50
    yes_full, yes_rec = position_size(p_no_win, pm_no_win, 1000.0)
    # The fixed check_trade applies this same flip internally for NO.
    prop = _proposal(p_model=0.30, p_market=0.50, side="NO")
    result = check_trade(prop)
    assert result.kelly_size == yes_full
    assert result.position_size == yes_rec


# ─── EV gate — the production bug ────────────────────────────────────────

def test_no_side_ev_passes_with_large_edge():
    """The Virginia Redistricting scenario from the 2026-04-17 cloud run.
    Under the old code this would fail EV_FAIL; after the fix it's highly +EV."""
    prop = _proposal(
        market_id="R96CQ5gEcn",
        p_model=0.63,
        p_market=0.89,
        side="NO",
    )
    result = check_trade(prop)
    assert result.expected_value > 0, (
        f"NO bet at p_model={prop.p_model}, p_market={prop.p_market} should be +EV. "
        f"Got {result.expected_value}. Regression of the 2026-04-17 NO-side bug."
    )
    # And the trade should actually pass (no EV_FAIL in failures).
    assert not any(f.startswith("EV_FAIL") for f in result.failures)


def test_yes_side_ev_still_computed_correctly():
    """Sanity: fix shouldn't change YES EV behavior."""
    prop = _proposal(p_model=0.70, p_market=0.50, side="YES")
    result = check_trade(prop)
    # Payoff b = (1/0.50) - 1 = 1; EV = 0.70 * 1 - 0.30 = 0.40
    assert result.expected_value == pytest.approx(0.40, abs=1e-4)


def test_no_side_ev_negative_when_model_agrees_with_market():
    """A NO bet where you DON'T actually think YES is less likely should be -EV."""
    # p_model=0.60, p_market=0.50: you agree YES is slightly more likely, betting
    # NO would be a mistake.
    prop = _proposal(p_model=0.60, p_market=0.50, side="NO")
    result = check_trade(prop)
    assert result.expected_value < 0


# ─── Size cap — rounding regression ──────────────────────────────────────

def test_size_never_exceeds_max_allowed_due_to_rounding():
    """position_size rounds rec_size to 2dp; this used to let it tick above
    max_allowed (also rounded) by 0.005. The fix clamps after rounding."""
    # Pick p/pm that produce a rec_size near the cap.
    bankroll = 1099.75
    max_allowed = round(bankroll * BANKROLL["max_position_pct"], 2)
    # Big edge => position_size returns min(f_frac*br, max_size) then rounds.
    _, rec = position_size(0.99, 0.01, bankroll)
    assert rec <= max_allowed
