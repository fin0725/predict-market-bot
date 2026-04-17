"""Manifold Markets implementation of PredictionMarketClient."""
import os
from typing import List, Dict

import requests

from clients.base import PredictionMarketClient


class ManifoldClient(PredictionMarketClient):
    BASE = "https://api.manifold.markets/v0"

    def __init__(self, api_key: str = None, timeout: int = 10):
        self.api_key = api_key or os.environ.get("MANIFOLD_API_KEY", "")
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Key {self.api_key}"
        return h

    def get_balance(self) -> float:
        resp = requests.get(f"{self.BASE}/me", headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        return float(resp.json().get("balance", 0.0))

    def get_open_positions(self) -> List[Dict]:
        resp = requests.get(f"{self.BASE}/bets", headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        return [b for b in data if not b.get("isFilled") is False]

    def place_order(self, market_id: str, side: str, amount: float, limit_prob: float) -> Dict:
        if side not in ("YES", "NO"):
            raise ValueError(f"side must be 'YES' or 'NO', got {side!r}")
        body = {
            "contractId": market_id,
            "outcome": side,
            "amount": amount,
            "limitProb": limit_prob,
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
