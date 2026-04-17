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
