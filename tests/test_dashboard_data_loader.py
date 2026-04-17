"""Tests for dashboard data loader."""
import json
import os

import pytest

from dashboard.data_loader import (
    get_kpis,
    get_open_positions,
    get_recent_activity,
    get_closed_trades,
    get_all_predictions,
    get_failure_summary,
)
from scripts.calibration import log_prediction, record_resolution
from scripts.log_paths import trades_path, ensure_current_month_dir
import position_registry
import bankroll


def _write_trade(row):
    ensure_current_month_dir()
    with open(trades_path(), "a") as f:
        f.write(json.dumps(row) + "\n")


def test_get_kpis_with_no_data(tmp_logs):
    kpis = get_kpis()
    assert kpis["bankroll"] == 10000.0
    assert kpis["open_count"] == 0
    assert kpis["status"] in ("Running", "Stopped")


def test_get_kpis_reflects_stop_file(tmp_logs):
    open("STOP", "w").close()
    assert get_kpis()["status"] == "Stopped"


def test_get_open_positions_returns_registry_rows(tmp_logs):
    position_registry.add_position(
        market_id="m1", question="Will Fed cut?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.65,
        expires_at="2026-12-31T00:00:00Z",
    )
    positions = get_open_positions()
    assert len(positions) == 1
    assert positions[0]["market_id"] == "m1"


def test_get_recent_activity_blends_predictions_and_trades(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    _write_trade({"market_id": "m1", "status": "PLACED",
                  "side": "YES", "size": 100, "logged_at": "2026-04-17T10:00:00Z"})
    activity = get_recent_activity(limit=10)
    assert len(activity) >= 2
    types = [a["type"] for a in activity]
    assert "PRED" in types
    assert "TRADE" in types


def test_get_closed_trades_filters_resolved(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    record_resolution("m1", outcome=1)
    closed = get_closed_trades()
    assert len(closed) == 1
    assert closed[0]["outcome"] == 1


def test_get_all_predictions_returns_traded_and_skipped(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    log_prediction({
        "market_id": "m2", "question": "Q2?", "p_model": 0.51, "p_market": 0.5,
        "edge": 0.01, "side": "YES", "confidence": "VERY_LOW", "sources_used": 3,
        "skip_trade": True, "skip_reason": "LOW_CONFIDENCE",
    })
    rows = get_all_predictions()
    assert len(rows) == 2
    assert any(r.get("skip_trade") for r in rows)


def test_get_failure_summary_parses_log(tmp_logs):
    os.makedirs("references", exist_ok=True)
    with open("references/failure_log.md", "w") as f:
        f.write("# Failure Log\n\n"
                "| Date | Market | Predicted | Outcome | Loss | Category | Lesson |\n"
                "|------|--------|-----------|---------|------|----------|--------|\n"
                "| 2026-04-12 | GPT-5 by May? | 0.78 | 0 | -250 | bad_prediction | hype anchored |\n"
                "| 2026-04-10 | EU vote | 0.61 | 0 | -150 | external_shock | last-minute opposition |\n")
    summary = get_failure_summary()
    assert summary["total"] == 2
    assert "bad_prediction" in summary["by_category"]
    assert summary["by_category"]["bad_prediction"] == 1
    assert len(summary["recent"]) == 2
