"""Polymarket stub — to be implemented when geo-blocking and EIP-712 signing is solved."""
from typing import List, Dict

from clients.base import PredictionMarketClient


class PolymarketClient(PredictionMarketClient):
    """Not yet implemented. See spec section 7 for migration plan."""

    _MSG = "PolymarketClient not yet implemented; use ManifoldClient for now."

    def get_balance(self) -> float:
        raise NotImplementedError(self._MSG)

    def get_open_positions(self) -> List[Dict]:
        raise NotImplementedError(self._MSG)

    def place_order(self, market_id: str, side: str, amount: float, limit_prob: float) -> Dict:
        raise NotImplementedError(self._MSG)

    def cancel_order(self, order_id: str) -> Dict:
        raise NotImplementedError(self._MSG)

    def get_market_price(self, market_id: str) -> float:
        raise NotImplementedError(self._MSG)
