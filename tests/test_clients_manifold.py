"""Tests for ManifoldClient using mocked HTTP."""
from unittest.mock import patch, MagicMock

import pytest

from clients.manifold import ManifoldClient


@pytest.fixture
def client():
    return ManifoldClient(api_key="test_key_xyz")


def _mock_response(payload, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


def test_get_market_price_returns_float(client):
    with patch("clients.manifold.requests.get") as mock_get:
        mock_get.return_value = _mock_response({"probability": 0.42})
        price = client.get_market_price("abc")
        assert price == 0.42
        mock_get.assert_called_once()


def test_get_balance_calls_me_endpoint(client):
    with patch("clients.manifold.requests.get") as mock_get:
        mock_get.return_value = _mock_response({"balance": 9500.5})
        bal = client.get_balance()
        assert bal == 9500.5
        url = mock_get.call_args[0][0]
        assert "/me" in url


def test_place_order_yes_sends_correct_payload(client):
    with patch("clients.manifold.requests.post") as mock_post:
        mock_post.return_value = _mock_response({"betId": "bet_123"})
        result = client.place_order("market_abc", "YES", 100.0, limit_prob=0.49)
        assert result == {"betId": "bet_123"}
        body = mock_post.call_args.kwargs["json"]
        assert body["contractId"] == "market_abc"
        assert body["outcome"] == "YES"
        assert body["amount"] == 100.0
        assert body["limitProb"] == 0.49


def test_place_order_invalid_side_raises(client):
    with pytest.raises(ValueError):
        client.place_order("market_abc", "MAYBE", 100.0, limit_prob=0.5)


def test_get_open_positions_returns_list(client):
    with patch("clients.manifold.requests.get") as mock_get:
        mock_get.return_value = _mock_response([
            {"id": "p1", "contractId": "m1", "outcome": "YES", "shares": 100,
             "isFilled": False},
        ])
        positions = client.get_open_positions()
        assert len(positions) == 1
        assert positions[0]["contractId"] == "m1"


def test_get_open_positions_filters_filled(client):
    with patch("clients.manifold.requests.get") as mock_get:
        mock_get.return_value = _mock_response([
            {"id": "p1", "contractId": "m1", "isFilled": False},
            {"id": "p2", "contractId": "m2", "isFilled": True},
            {"id": "p3", "contractId": "m3"},  # no isFilled key
        ])
        positions = client.get_open_positions()
        # Only p1 (isFilled=False) should be considered an open order
        ids = [p["id"] for p in positions]
        assert "p1" in ids
        assert "p2" not in ids
