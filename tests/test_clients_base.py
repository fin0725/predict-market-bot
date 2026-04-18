"""Tests for PredictionMarketClient abstract base class."""
import pytest

from clients.base import PredictionMarketClient


def test_cannot_instantiate_base_class_directly():
    with pytest.raises(TypeError):
        PredictionMarketClient()


def test_subclass_must_implement_all_methods():
    class Incomplete(PredictionMarketClient):
        def get_balance(self) -> float:
            return 0.0

    with pytest.raises(TypeError):
        Incomplete()


def test_complete_subclass_can_instantiate():
    class Complete(PredictionMarketClient):
        def get_balance(self) -> float: return 0.0
        def get_open_positions(self) -> list: return []
        def place_order(self, market_id, side, amount): return {}
        def cancel_order(self, order_id): return {}
        def get_market_price(self, market_id): return 0.5
        def get_market_close_time(self, market_id): return None
        def sell_shares(self, market_id, side, shares=None): return {}
        def get_filled_bets(self, market_id=None): return []

    client = Complete()
    assert client.get_balance() == 0.0
