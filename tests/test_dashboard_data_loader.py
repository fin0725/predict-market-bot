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
    # Activity tags now use the concrete execute.py outcome
    # (PLACED / SKIPPED / BLOCKED) rather than a generic "TRADE" label.
    assert "PLACED" in types


def test_get_closed_trades_filters_resolved(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    _write_trade({"market_id": "m1", "status": "PLACED", "side": "YES",
                  "size": 100, "logged_at": "2026-04-17T10:00:00Z"})
    record_resolution("m1", outcome=1)
    closed = get_closed_trades()
    assert len(closed) == 1
    assert closed[0]["outcome"] == 1


def test_get_closed_trades_excludes_skipped_predictions(tmp_logs):
    """A SKIPPED prediction that later resolves must not appear as a closed
    trade — nothing was actually traded. Regression for the 2026-04-19
    dashboard-overcount bug where Bitcoin $78K appeared as a closed trade
    despite never reaching execute.py."""
    log_prediction({
        "market_id": "m_skip", "question": "Skipped market",
        "p_model": 0.8, "p_market": 0.5, "edge": 0.3, "side": "YES",
        "confidence": "HIGH", "sources_used": 10,
        "skip_trade": True, "skip_reason": "edge too small",
    })
    record_resolution("m_skip", outcome=1)
    closed = get_closed_trades()
    assert all(c["market_id"] != "m_skip" for c in closed), (
        f"skipped prediction leaked into closed trades: {closed}"
    )


def test_get_closed_trades_excludes_blocked_predictions(tmp_logs):
    """A prediction that was logged but BLOCKED by execute.py (risk gate,
    slippage, etc.) must not appear — no PLACED row ever existed."""
    log_prediction({
        "market_id": "m_blocked", "question": "Blocked market",
        "p_model": 0.8, "p_market": 0.5, "edge": 0.3, "side": "YES",
        "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    _write_trade({"market_id": "m_blocked", "status": "BLOCKED",
                  "reason": "EXPOSURE_FAIL",
                  "logged_at": "2026-04-17T10:00:00Z"})
    record_resolution("m_blocked", outcome=1)
    closed = get_closed_trades()
    assert all(c["market_id"] != "m_blocked" for c in closed)


def test_get_closed_trades_dedupes_market_with_placed_plus_skipped(tmp_logs):
    """When Claude predicts the same market in two runs — once PLACED,
    once SKIPPED — only the placed prediction should surface. Regression
    for Hawks vs Knicks appearing twice on 2026-04-19."""
    # Run 1: Claude predicts and execute PLACES the trade.
    log_prediction({
        "market_id": "m_dup", "question": "Dup market",
        "p_model": 0.27, "p_market": 0.89, "edge": -0.62, "side": "NO",
        "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    _write_trade({"market_id": "m_dup", "status": "PLACED", "side": "NO",
                  "size": 52, "logged_at": "2026-04-18T08:07:00Z"})
    # Run 2: Claude predicts again but skip_trade=true (position already held).
    log_prediction({
        "market_id": "m_dup", "question": "Dup market",
        "p_model": 0.32, "p_market": 0.89, "edge": -0.57, "side": "NO",
        "confidence": "HIGH", "sources_used": 10,
        "skip_trade": True, "skip_reason": "already held",
    })
    record_resolution("m_dup", outcome=0)
    closed = get_closed_trades()
    matching = [c for c in closed if c["market_id"] == "m_dup"]
    assert len(matching) == 1, f"Expected 1 row, got {len(matching)}: {matching}"
    assert matching[0]["p_model"] == 0.27  # the non-skipped one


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


def test_get_all_predictions_tags_exec_status_from_trades(tmp_logs):
    """Each prediction should surface its actual execution status (PLACED,
    BLOCKED, SKIPPED) joined from trades.jsonl — not just the intended side.
    This fixes the UX bug where BLOCKED trades looked placed because the
    template only showed the predicted side."""
    from scripts.log_paths import ensure_current_month_dir, trades_path

    ensure_current_month_dir()
    # Three predictions, same run
    log_prediction({
        "market_id": "placed_ok", "question": "P?",
        "p_model": 0.7, "p_market": 0.3, "edge": 0.4,
        "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False, "logged_at": "2026-04-20T12:13:00+00:00",
    })
    log_prediction({
        "market_id": "blocked_503", "question": "B?",
        "p_model": 0.6, "p_market": 0.4, "edge": 0.2,
        "side": "NO", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False, "logged_at": "2026-04-20T12:13:10+00:00",
    })
    log_prediction({
        "market_id": "retried", "question": "R?",
        "p_model": 0.8, "p_market": 0.3, "edge": 0.5,
        "side": "NO", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False, "logged_at": "2026-04-20T12:13:20+00:00",
    })
    # Matching trade rows: one PLACED, one BLOCKED, one BLOCKED then PLACED on retry.
    import json as _json
    with open(trades_path(), "w", encoding="utf-8") as f:
        rows = [
            {"status": "PLACED",  "market_id": "placed_ok",
             "logged_at": "2026-04-20T12:13:05+00:00"},
            {"status": "BLOCKED", "market_id": "blocked_503",
             "reason": "PRICE_FETCH_FAILED: 503",
             "logged_at": "2026-04-20T12:13:12+00:00"},
            {"status": "BLOCKED", "market_id": "retried",
             "reason": "PRICE_FETCH_FAILED: 503",
             "logged_at": "2026-04-20T12:13:25+00:00"},
            {"status": "PLACED",  "market_id": "retried",
             "logged_at": "2026-04-20T12:14:05+00:00"},
        ]
        for r in rows:
            f.write(_json.dumps(r) + "\n")

    predictions = {r["market_id"]: r for r in get_all_predictions()}
    assert predictions["placed_ok"].get("exec_status") == "PLACED"
    assert predictions["blocked_503"].get("exec_status") == "BLOCKED"
    assert predictions["blocked_503"].get("exec_reason", "").startswith(
        "PRICE_FETCH_FAILED"
    )
    # Retry path: PLACED must win even though BLOCKED is chronologically closer.
    assert predictions["retried"].get("exec_status") == "PLACED"


def test_get_all_predictions_exec_status_none_when_no_trade_row(tmp_logs):
    """A prediction with no corresponding trades.jsonl row (e.g. the run
    crashed before execute.py wrote a status) stays exec_status=None."""
    log_prediction({
        "market_id": "orphan", "question": "O?",
        "p_model": 0.5, "p_market": 0.5, "edge": 0.0,
        "side": "YES", "confidence": "HIGH", "sources_used": 5,
        "skip_trade": False, "logged_at": "2026-04-20T12:13:00+00:00",
    })
    rows = get_all_predictions()
    assert rows[0].get("exec_status") is None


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
