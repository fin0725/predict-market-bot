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
