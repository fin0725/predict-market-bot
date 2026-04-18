"""Polymarket stub — to be implemented when geo-blocking and EIP-712 signing is solved."""
from datetime import datetime
from typing import List, Dict, Optional

from clients.base import PredictionMarketClient


class PolymarketClient(PredictionMarketClient):
    """Not yet implemented. See spec section 7 for migration plan."""

    _MSG = "PolymarketClient not yet implemented; use ManifoldClient for now."

    def get_balance(self) -> float:
        raise NotImplementedError(self._MSG)

    def get_open_positions(self) -> List[Dict]:
        raise NotImplementedError(self._MSG)

    def place_order(self, market_id: str, side: str, amount: float) -> Dict:
        raise NotImplementedError(self._MSG)

    def cancel_order(self, order_id: str) -> Dict:
        raise NotImplementedError(self._MSG)

    def get_market_price(self, market_id: str) -> float:
        raise NotImplementedError(self._MSG)

    def get_market_close_time(self, market_id: str) -> Optional[datetime]:
        raise NotImplementedError(self._MSG)

    def sell_shares(
        self, market_id: str, side: str, shares: Optional[float] = None,
    ) -> Dict:
        raise NotImplementedError(self._MSG)

    def get_filled_bets(self, market_id: Optional[str] = None) -> List[Dict]:
        raise NotImplementedError(self._MSG)
