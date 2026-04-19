"""Tests for the v2 calibration module."""
import json
import os
from datetime import datetime, timezone

import pytest

from scripts.calibration import (
    log_prediction,
    record_resolution,
    compute_metrics,
    write_performance_md,
)
from scripts.log_paths import predictions_path, performance_md_path


def _read_jsonl(path):
    with open(path, "r") as f:
        return [json.loads(line) for line in f if line.strip()]


def test_log_prediction_appends_to_jsonl(tmp_logs):
    log_prediction({
        "market_id": "m1",
        "question": "Q?",
        "p_model": 0.7,
        "p_market": 0.5,
        "edge": 0.2,
        "side": "YES",
        "confidence": "HIGH",
        "sources_used": 12,
        "skip_trade": False,
    })
    rows = _read_jsonl(predictions_path())
    assert len(rows) == 1
    assert rows[0]["market_id"] == "m1"
    assert "logged_at" in rows[0]


def test_log_prediction_dedupes_open_market(tmp_logs):
    """If a prediction for market m1 is already logged and unresolved, no new line is added."""
    base = {
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 12,
        "skip_trade": False,
    }
    log_prediction(base)
    log_prediction(base)
    rows = _read_jsonl(predictions_path())
    assert len(rows) == 1


def test_record_resolution_updates_outcome(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 12,
        "skip_trade": False,
    })
    record_resolution("m1", outcome=1)
    rows = _read_jsonl(predictions_path())
    assert rows[0]["outcome"] == 1
    assert "brier_component" in rows[0]
    assert rows[0]["brier_component"] == pytest.approx((0.7 - 1) ** 2)


def test_compute_metrics_with_resolutions(tmp_logs):
    """Brier, win rate, sample sizes are correctly computed."""
    for i, (p, side, outcome) in enumerate([
        (0.7, "YES", 1),
        (0.6, "YES", 1),
        (0.4, "NO", 0),
        (0.55, "YES", 0),
    ]):
        log_prediction({
            "market_id": f"m{i}", "question": "Q?", "p_model": p, "p_market": 0.5,
            "edge": p - 0.5, "side": side, "confidence": "HIGH", "sources_used": 10,
            "skip_trade": False,
        })
        record_resolution(f"m{i}", outcome=outcome)

    m = compute_metrics()
    assert m["resolved_count"] == 4
    assert m["win_rate"] == pytest.approx(3 / 4)
    expected_brier = ((0.7-1)**2 + (0.6-1)**2 + (0.4-0)**2 + (0.55-0)**2) / 4
    assert m["brier_score"] == pytest.approx(expected_brier)


def test_skipped_prediction_with_high_confidence_counts_in_brier(tmp_logs):
    """A skip_trade=true prediction where Claude committed to a real p_model
    (HIGH confidence, sources >= 8) should still count in calibration metrics.
    This is valuable signal about Claude's probability calibration regardless
    of whether the bot placed a trade."""
    log_prediction({
        "market_id": "m_skip", "question": "Edge too small but confident",
        "p_model": 0.96, "p_market": 0.95, "edge": 0.01, "side": "YES",
        "confidence": "HIGH", "sources_used": 10,
        "skip_trade": True, "skip_reason": "edge too small",
    })
    record_resolution("m_skip", outcome=1)
    m = compute_metrics()
    assert m["resolved_count"] == 1
    assert m["brier_score"] == pytest.approx((0.96 - 1) ** 2)


def test_very_low_confidence_skip_excluded_from_brier(tmp_logs):
    """VERY_LOW confidence means Claude explicitly flagged p_model as a guess.
    Including it would pollute Brier with noise. Must be excluded regardless
    of skip_reason or source count."""
    log_prediction({
        "market_id": "m_noisy", "question": "Hyper-personal event",
        "p_model": 0.4, "p_market": 0.4, "edge": 0.0, "side": "NO",
        "confidence": "VERY_LOW", "sources_used": 0,
        "skip_trade": True, "skip_reason": "0 external sources",
    })
    record_resolution("m_noisy", outcome=1)
    m = compute_metrics()
    assert m["resolved_count"] == 0, "VERY_LOW confidence must not pollute Brier"


def test_medium_confidence_thin_sources_still_counts(tmp_logs):
    """Claude's own confidence field is the gate; source count is not a
    secondary filter. MEDIUM confidence with few sources still represents
    a real probability commit."""
    log_prediction({
        "market_id": "m_thin", "question": "Thin research",
        "p_model": 0.7, "p_market": 0.5, "edge": 0.2, "side": "YES",
        "confidence": "MEDIUM", "sources_used": 3,
        "skip_trade": True, "skip_reason": "insufficient research depth",
    })
    record_resolution("m_thin", outcome=1)
    m = compute_metrics()
    assert m["resolved_count"] == 1
    assert m["brier_score"] == pytest.approx((0.7 - 1) ** 2)


def test_mixed_placed_and_skipped_combined_in_brier(tmp_logs):
    """Two non-skipped trades + one valid skipped prediction = 3 in sample."""
    # Placed trade that won.
    log_prediction({
        "market_id": "m_placed_win", "question": "Q1",
        "p_model": 0.8, "p_market": 0.5, "edge": 0.3, "side": "YES",
        "confidence": "HIGH", "sources_used": 10, "skip_trade": False,
    })
    record_resolution("m_placed_win", outcome=1)
    # Placed trade that lost.
    log_prediction({
        "market_id": "m_placed_lose", "question": "Q2",
        "p_model": 0.7, "p_market": 0.5, "edge": 0.2, "side": "YES",
        "confidence": "HIGH", "sources_used": 10, "skip_trade": False,
    })
    record_resolution("m_placed_lose", outcome=0)
    # Valid skipped prediction (edge too small, but high confidence).
    log_prediction({
        "market_id": "m_skip_valid", "question": "Q3",
        "p_model": 0.9, "p_market": 0.88, "edge": 0.02, "side": "YES",
        "confidence": "HIGH", "sources_used": 10,
        "skip_trade": True, "skip_reason": "edge < 4%",
    })
    record_resolution("m_skip_valid", outcome=1)
    # Noisy skipped (must be excluded).
    log_prediction({
        "market_id": "m_skip_noisy", "question": "Q4",
        "p_model": 0.5, "p_market": 0.5, "edge": 0.0, "side": "NO",
        "confidence": "VERY_LOW", "sources_used": 0,
        "skip_trade": True, "skip_reason": "0 sources",
    })
    record_resolution("m_skip_noisy", outcome=1)

    m = compute_metrics()
    assert m["resolved_count"] == 3
    # Win rate counts side-correct calls: m_placed_win (YES→1 ✓),
    # m_placed_lose (YES→0 ✗), m_skip_valid (YES→1 ✓) → 2/3.
    assert m["win_rate"] == pytest.approx(2 / 3)
    expected_brier = ((0.8-1)**2 + (0.7-0)**2 + (0.9-1)**2) / 3
    assert m["brier_score"] == pytest.approx(expected_brier)


def test_write_performance_md_creates_file(tmp_logs):
    write_performance_md({
        "resolved_count": 0,
        "win_rate": 0.0,
        "brier_score": None,
        "open_count": 0,
        "skipped_count": 0,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    })
    assert os.path.exists(performance_md_path())
    body = open(performance_md_path()).read()
    assert "# PolyBot Performance" in body
