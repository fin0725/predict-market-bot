"""Tests for dashboard FastAPI routes (read-only views)."""
import os

import pytest
from fastapi.testclient import TestClient

from dashboard.server import app


@pytest.fixture
def client(tmp_logs):
    return TestClient(app)


def test_overview_returns_html(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "PolyBot" in r.text


def test_positions_route(client):
    r = client.get("/positions")
    assert r.status_code == 200
    assert "Open Positions" in r.text or "open positions" in r.text.lower()


def test_history_route(client):
    r = client.get("/history")
    assert r.status_code == 200


def test_predictions_route(client):
    r = client.get("/predictions")
    assert r.status_code == 200


def test_predictions_page_distinguishes_blocked_from_placed(client, tmp_logs):
    """When a prediction led to a BLOCKED trade, the page should render
    'Blocked' (not the intended side) so users don't mistake external
    failures (503s, risk vetoes) for successful placements."""
    import json as _json
    from scripts.log_paths import ensure_current_month_dir, predictions_path, trades_path

    ensure_current_month_dir()
    pred = {
        "market_id": "blocked_m", "question": "Did it place?",
        "p_model": 0.55, "p_market": 0.16, "edge": 0.39,
        "side": "YES", "confidence": "HIGH", "sources_used": 14,
        "skip_trade": False, "skip_reason": None,
        "logged_at": "2026-04-20T12:13:00+00:00",
        "outcome": None, "brier_component": None,
    }
    with open(predictions_path(), "w", encoding="utf-8") as f:
        f.write(_json.dumps(pred) + "\n")
    with open(trades_path(), "w", encoding="utf-8") as f:
        f.write(_json.dumps({
            "status": "BLOCKED", "market_id": "blocked_m",
            "reason": "PRICE_FETCH_FAILED: 503 Server Error",
            "logged_at": "2026-04-20T12:13:05+00:00",
        }) + "\n")

    r = client.get("/predictions")
    assert r.status_code == 200
    assert "Blocked" in r.text
    assert "503" in r.text  # reason surfaced somewhere (title or body)


def test_predictions_page_has_ends_column(client, tmp_logs, monkeypatch):
    """The predictions table should render an 'Ends' column header plus the
    formatted close_time for any prediction that carries one."""
    import json as _json
    from scripts.log_paths import ensure_current_month_dir, predictions_path

    ensure_current_month_dir()
    row = {
        "market_id": "xyz",
        "question": "Will something happen?",
        "p_model": 0.5, "p_market": 0.4, "edge": 0.1,
        "side": "YES", "confidence": "HIGH", "sources_used": 3,
        "skip_trade": False, "skip_reason": None,
        "logged_at": "2026-04-20T12:00:00+00:00",
        "close_time": "2026-05-10T12:00:00+00:00",
        "outcome": None, "brier_component": None,
    }
    with open(predictions_path(), "w", encoding="utf-8") as f:
        f.write(_json.dumps(row) + "\n")

    r = client.get("/predictions")
    assert r.status_code == 200
    assert "Ends" in r.text
    assert "2026-05-10" in r.text


def test_failures_route(client):
    r = client.get("/failures")
    assert r.status_code == 200


def test_kpis_json_endpoint(client):
    r = client.get("/api/kpis")
    assert r.status_code == 200
    body = r.json()
    assert "bankroll" in body
    assert "status" in body


def test_etag_returns_304_on_match(client):
    r1 = client.get("/api/kpis")
    etag = r1.headers.get("etag")
    assert etag
    r2 = client.get("/api/kpis", headers={"If-None-Match": etag})
    assert r2.status_code == 304


def test_stop_endpoint_creates_file(client, tmp_logs):
    r = client.post("/api/control/stop")
    assert r.status_code == 200
    assert os.path.exists("STOP")


def test_resume_endpoint_removes_file(client, tmp_logs):
    open("STOP", "w").close()
    r = client.post("/api/control/resume")
    assert r.status_code == 200
    assert not os.path.exists("STOP")


def test_force_scan_endpoint_creates_trigger(client, tmp_logs):
    r = client.post("/api/control/force-scan")
    assert r.status_code == 200
    assert os.path.exists("TRIGGER_NOW")


def test_force_scan_rate_limited_returns_429(client, tmp_logs):
    client.post("/api/control/force-scan")
    r2 = client.post("/api/control/force-scan")
    assert r2.status_code == 429


def test_close_position_endpoint_enqueues(client, tmp_logs):
    r = client.post("/api/control/close-position",
                    json={"market_id": "m1", "reason": "manual review"})
    assert r.status_code == 200
    assert os.path.exists("state/pending_actions.jsonl")
