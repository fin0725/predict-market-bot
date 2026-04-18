"""Polymarket client is a stub — every method must raise NotImplementedError."""
import pytest

from clients.polymarket import PolymarketClient


@pytest.fixture
def client():
    return PolymarketClient()


def test_get_balance_raises(client):
    with pytest.raises(NotImplementedError):
        client.get_balance()


def test_get_open_positions_raises(client):
    with pytest.raises(NotImplementedError):
        client.get_open_positions()


def test_place_order_raises(client):
    with pytest.raises(NotImplementedError):
        client.place_order("m", "YES", 1.0)


def test_cancel_order_raises(client):
    with pytest.raises(NotImplementedError):
        client.cancel_order("o")


def test_get_market_price_raises(client):
    with pytest.raises(NotImplementedError):
        client.get_market_price("m")


def test_get_market_close_time_raises(client):
    with pytest.raises(NotImplementedError):
        client.get_market_close_time("m")


def test_sell_shares_raises(client):
    with pytest.raises(NotImplementedError):
        client.sell_shares("m", "YES")


def test_get_filled_bets_raises(client):
    with pytest.raises(NotImplementedError):
        client.get_filled_bets()
