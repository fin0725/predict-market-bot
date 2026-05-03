"""Tests for resolve.py: outcome parsing, post-mortem queueing, registry cleanup."""
import json
import os
from unittest.mock import patch, MagicMock

import pytest

import resolve
import position_registry
from scripts.calibration import log_prediction
from scripts.log_paths import pending_postmortems_path


def test_parse_outcome_yes():
    assert resolve.parse_outcome({"isResolved": True, "resolution": "YES"}) == 1


def test_parse_outcome_no():
    assert resolve.parse_outcome({"isResolved": True, "resolution": "NO"}) == 0


def test_parse_outcome_cancel():
    assert resolve.parse_outcome({"isResolved": True, "resolution": "CANCEL"}) is None


def test_parse_outcome_open():
    assert resolve.parse_outcome({"isResolved": False}) is None


def test_resolve_open_predictions_removes_from_registry(tmp_logs, monkeypatch):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 12,
        "skip_trade": False,
    })
    position_registry.add_position(
        market_id="m1", question="Q?", side="YES", entry_price=0.5, size=100,
        p_model_at_entry=0.7, expires_at="2026-12-31T00:00:00Z",
    )
    monkeypatch.setattr(
        resolve, "fetch_market",
        lambda mid: {"isResolved": True, "resolution": "YES"},
    )
    summary = resolve.run_resolve()
    assert summary["newly_resolved"] == 1
    assert not position_registry.is_held("m1")


def test_post_mortem_queued_when_prediction_far_off(tmp_logs, monkeypatch):
    log_prediction({
        "market_id": "m_bad", "question": "Q?", "p_model": 0.85, "p_market": 0.5,
        "edge": 0.35, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    monkeypatch.setattr(
        resolve, "fetch_market",
        lambda mid: {"isResolved": True, "resolution": "NO"},
    )
    resolve.run_resolve()
    with open(pending_postmortems_path()) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    assert len(rows) == 1
    assert rows[0]["market_id"] == "m_bad"
    assert rows[0]["predicted"] == 0.85
    assert rows[0]["actual"] == 0
    assert rows[0]["p_market_at_pred"] == 0.5


def test_resolve_decrements_current_exposure(tmp_logs, monkeypatch):
    import bankroll
    import position_registry
    from scripts.calibration import log_prediction

    # Set initial exposure
    state = bankroll.load_state()
    state["current_exposure"] = 500.0
    bankroll.save_state(state)

    # Track a position with size 200
    position_registry.add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=200, p_model_at_entry=0.7,
        expires_at="2026-12-31T00:00:00Z",
    )
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 12,
        "skip_trade": False,
    })

    monkeypatch.setattr(
        resolve, "fetch_market",
        lambda mid: {"isResolved": True, "resolution": "YES"},
    )
    resolve.run_resolve()

    # current_exposure should now be 500 - 200 = 300
    state_after = bankroll.load_state()
    assert state_after["current_exposure"] == 300.0


def test_resolve_clears_held_position_with_only_skip_trade_prediction(tmp_logs, monkeypatch):
    # Reproduces the dashboard-shows-10-but-Manifold-shows-1 incident:
    # log_prediction dedups on first open row per market_id, so a market
    # that was SKIPPED then later actually TRADED has only the skip_trade=True
    # row in predictions.jsonl. The old _iter_open_predictions filtered
    # those out, so resolve.py never checked Manifold and the position
    # lingered after the market resolved.
    log_prediction({
        "market_id": "m_skip_then_trade", "question": "Q?", "p_model": 0.95,
        "p_market": 0.99, "edge": 0.04, "side": "NO", "confidence": "HIGH",
        "sources_used": 12, "skip_trade": True,
    })
    position_registry.add_position(
        market_id="m_skip_then_trade", question="Q?", side="NO",
        entry_price=0.99, size=50, p_model_at_entry=0.05,
        expires_at="2026-12-31T00:00:00Z",
    )
    monkeypatch.setattr(
        resolve, "fetch_market",
        lambda mid: {"isResolved": True, "resolution": "NO"},
    )
    summary = resolve.run_resolve()
    assert summary["newly_resolved"] == 1
    assert not position_registry.is_held("m_skip_then_trade")


def test_post_mortem_not_queued_when_prediction_close(tmp_logs, monkeypatch):
    log_prediction({
        "market_id": "m_ok", "question": "Q?", "p_model": 0.55, "p_market": 0.5,
        "edge": 0.05, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    monkeypatch.setattr(
        resolve, "fetch_market",
        lambda mid: {"isResolved": True, "resolution": "YES"},
    )
    resolve.run_resolve()
    assert not os.path.exists(pending_postmortems_path()) \
        or os.path.getsize(pending_postmortems_path()) == 0
