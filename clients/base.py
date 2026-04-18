"""Abstract base class for prediction market clients."""
from abc import ABC, abstractmethod
from typing import List, Dict, Optional
from datetime import datetime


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
    def place_order(self, market_id: str, side: str, amount: float) -> Dict:
        """
        Place a market order that fills immediately against the AMM.
        side is 'YES' or 'NO', amount is in native units (M$ for Manifold).
        Slippage is bounded by the caller's pre-check in execute.py (2pp gate).
        Returns the platform's order response dict, which the caller should
        inspect for `isFilled` / `amount` / `shares` to confirm execution.
        """

    @abstractmethod
    def cancel_order(self, order_id: str) -> Dict:
        """Cancel a pending order by id."""

    @abstractmethod
    def get_market_price(self, market_id: str) -> float:
        """Return current market price (probability) as float in [0, 1]."""

    @abstractmethod
    def get_market_close_time(self, market_id: str) -> Optional[datetime]:
        """Return the market's scheduled close time as a UTC datetime, or None."""
