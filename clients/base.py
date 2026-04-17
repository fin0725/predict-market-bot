"""Abstract base class for prediction market clients."""
from abc import ABC, abstractmethod
from typing import List, Dict


class PredictionMarketClient(ABC):
    """
    Platform-agnostic interface for prediction-market exchanges.

    Implementations: ManifoldClient (paper money), PolymarketClient (real, future).
    All values are denominated in the platform's native unit (Mana for Manifold,
    USDC for Polymarket).
    """

    @abstractmethod
    def get_balance(self) -> float:
        """Return current available balance."""

    @abstractmethod
    def get_open_positions(self) -> List[Dict]:
        """Return list of open positions on the platform."""

    @abstractmethod
    def place_order(self, market_id: str, side: str, amount: float, limit_prob: float) -> Dict:
        """
        Place a limit order. side is 'YES' or 'NO', amount in native units,
        limit_prob is the maximum price (probability) you're willing to accept.
        Returns the platform's order response dict.
        """

    @abstractmethod
    def cancel_order(self, order_id: str) -> Dict:
        """Cancel a pending order by id."""

    @abstractmethod
    def get_market_price(self, market_id: str) -> float:
        """Return current market price (probability) as float in [0, 1]."""
