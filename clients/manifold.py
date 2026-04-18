"""Manifold Markets implementation of PredictionMarketClient."""
import os
from datetime import datetime, timezone
from typing import List, Dict, Optional

import requests

from clients.base import PredictionMarketClient


class ManifoldClient(PredictionMarketClient):
    BASE = "https://api.manifold.markets/v0"

    def __init__(self, api_key: str = None, timeout: int = 10):
        self.api_key = api_key or os.environ.get("MANIFOLD_API_KEY", "")
        self.timeout = timeout
        self._user_id: str = ""

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Key {self.api_key}"
        return h

    def _me(self) -> Dict:
        resp = requests.get(f"{self.BASE}/me", headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def _my_user_id(self) -> str:
        if not self._user_id:
            self._user_id = self._me().get("id", "")
        return self._user_id

    def get_balance(self) -> float:
        return float(self._me().get("balance", 0.0))

    def get_open_positions(self) -> List[Dict]:
        """Return this account's unfilled, non-cancelled bets (pending limits)."""
        user_id = self._my_user_id()
        resp = requests.get(
            f"{self.BASE}/bets",
            headers=self._headers(),
            params={"userId": user_id, "limit": 1000},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return [
            b for b in resp.json()
            if b.get("isFilled") is False and not b.get("isCancelled")
        ]

    def place_order(self, market_id: str, side: str, amount: float) -> Dict:
        """Place a market order (no limitProb) — fills immediately against the AMM.

        Callers must check the response's `isFilled` / `amount` / `shares` to
        confirm execution; Manifold can still reject (insufficient balance,
        closed market, etc.) and return a non-filled shape.
        """
        if side not in ("YES", "NO"):
            raise ValueError(f"side must be 'YES' or 'NO', got {side!r}")
        body = {
            "contractId": market_id,
            "outcome": side,
            "amount": amount,
        }
        resp = requests.post(
            f"{self.BASE}/bet",
            headers=self._headers(),
            json=body,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def cancel_order(self, order_id: str) -> Dict:
        resp = requests.post(
            f"{self.BASE}/bet/cancel/{order_id}",
            headers=self._headers(),
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def get_market_price(self, market_id: str) -> float:
        resp = requests.get(f"{self.BASE}/market/{market_id}", timeout=self.timeout)
        resp.raise_for_status()
        return float(resp.json().get("probability", 0.5))

    def get_market_close_time(self, market_id: str) -> Optional[datetime]:
        resp = requests.get(f"{self.BASE}/market/{market_id}", timeout=self.timeout)
        resp.raise_for_status()
        ct = resp.json().get("closeTime")
        if not ct:
            return None
        return datetime.fromtimestamp(ct / 1000, tz=timezone.utc)
