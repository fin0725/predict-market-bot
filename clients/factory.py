"""Returns the active PredictionMarketClient based on the PLATFORM env var."""
import os

from clients.base import PredictionMarketClient
from clients.manifold import ManifoldClient
from clients.polymarket import PolymarketClient


def get_client() -> PredictionMarketClient:
    platform = os.environ.get("PLATFORM", "manifold").lower()
    if platform == "manifold":
        return ManifoldClient()
    if platform == "polymarket":
        return PolymarketClient()
    raise ValueError(f"Unknown platform: {platform!r}. Use 'manifold' or 'polymarket'.")
