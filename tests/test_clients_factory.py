"""Tests for client factory selecting active platform."""
import pytest

from clients.factory import get_client
from clients.manifold import ManifoldClient
from clients.polymarket import PolymarketClient


def test_default_returns_manifold(monkeypatch):
    monkeypatch.delenv("PLATFORM", raising=False)
    client = get_client()
    assert isinstance(client, ManifoldClient)


def test_explicit_manifold(monkeypatch):
    monkeypatch.setenv("PLATFORM", "manifold")
    client = get_client()
    assert isinstance(client, ManifoldClient)


def test_explicit_polymarket(monkeypatch):
    monkeypatch.setenv("PLATFORM", "polymarket")
    client = get_client()
    assert isinstance(client, PolymarketClient)


def test_unknown_platform_raises(monkeypatch):
    monkeypatch.setenv("PLATFORM", "kalshi")
    with pytest.raises(ValueError, match="Unknown platform"):
        get_client()
