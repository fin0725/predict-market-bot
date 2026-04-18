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
        mock_get.return_value = _mock_response({"id": "user_me", "balance": 9500.5})
        bal = client.get_balance()
        assert bal == 9500.5
        url = mock_get.call_args[0][0]
        assert "/me" in url


def test_place_order_yes_sends_market_order_payload(client):
    """Market order: no limitProb in the body."""
    with patch("clients.manifold.requests.post") as mock_post:
        mock_post.return_value = _mock_response({"betId": "bet_123", "isFilled": True, "amount": 100.0})
        result = client.place_order("market_abc", "YES", 100.0)
        assert result["betId"] == "bet_123"
        body = mock_post.call_args.kwargs["json"]
        assert body["contractId"] == "market_abc"
        assert body["outcome"] == "YES"
        assert body["amount"] == 100.0
        assert "limitProb" not in body, "market orders must not send limitProb"


def test_place_order_invalid_side_raises(client):
    with pytest.raises(ValueError):
        client.place_order("market_abc", "MAYBE", 100.0)


def test_get_market_close_time_parses_ms_timestamp(client):
    from datetime import datetime, timezone
    with patch("clients.manifold.requests.get") as mock_get:
        close_ms = int(datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
        mock_get.return_value = _mock_response({"closeTime": close_ms})
        dt = client.get_market_close_time("abc")
        assert dt == datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc)


def test_get_market_close_time_returns_none_when_missing(client):
    with patch("clients.manifold.requests.get") as mock_get:
        mock_get.return_value = _mock_response({"probability": 0.5})
        assert client.get_market_close_time("abc") is None


def test_get_open_positions_filters_to_this_user(client):
    """Must scope by userId so we don't pull every open limit on the platform."""
    with patch("clients.manifold.requests.get") as mock_get:
        # First call fetches /me for userId, second call fetches /bets.
        mock_get.side_effect = [
            _mock_response({"id": "user_me", "balance": 100}),
            _mock_response([
                {"id": "p1", "contractId": "m1", "isFilled": False, "isCancelled": False},
                {"id": "p2", "contractId": "m2", "isFilled": True,  "isCancelled": False},
                {"id": "p3", "contractId": "m3", "isFilled": False, "isCancelled": True},
            ]),
        ]
        positions = client.get_open_positions()
        # /bets call must pass userId=user_me
        bets_call = mock_get.call_args_list[1]
        assert bets_call.kwargs["params"]["userId"] == "user_me"
        # Only the truly-pending order survives
        ids = [p["id"] for p in positions]
        assert ids == ["p1"]
