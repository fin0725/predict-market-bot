"""Shared pytest fixtures for PolyBot tests."""
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

# Make project root importable
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))


@pytest.fixture
def tmp_logs(tmp_path, monkeypatch):
    """Provide temporary logs/ + state/ directories and chdir into the project root copy.

    `logs/` still exists for transient artifacts (scan CSVs, etc.).
    `state/` holds persisted artifacts (bankroll, positions, monthly JSONL, archive).
    """
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "archive").mkdir()
    (tmp_path / "references").mkdir()
    monkeypatch.chdir(tmp_path)
    return logs_dir


@pytest.fixture
def sample_market():
    """A representative Manifold market dict."""
    return {
        "id": "test_market_001",
        "question": "Will the Fed cut rates before June 2026?",
        "probability": 0.49,
        "totalLiquidity": 1500,
        "volume": 800,
        "closeTime": int((datetime.now(timezone.utc) + timedelta(days=20)).timestamp() * 1000),
        "outcomeType": "BINARY",
        "isResolved": False,
        "url": "https://manifold.markets/test/test-market-001",
    }


@pytest.fixture
def sample_prediction():
    """A representative Claude prediction output."""
    return {
        "market_id": "test_market_001",
        "question": "Will the Fed cut rates before June 2026?",
        "p_model": 0.67,
        "p_market": 0.49,
        "edge": 0.18,
        "side": "YES",
        "confidence": "HIGH",
        "reasoning": {
            "base_rate": "Historical Fed cuts in 8/12 cycles within similar windows.",
            "key_evidence_for": ["Reuters: officials signaled cut", "WSJ: clear path"],
            "key_evidence_against": ["FT: inflation surprise risk"],
            "crowd_signal": "r/economics top comments lean bullish",
            "bias_check": "May overweight recent news; weighed FT counter-evidence.",
            "final_reasoning": "Multiple HIGH-credibility sources align on a cut."
        },
        "sources_used": 24,
        "skip_trade": False,
        "skip_reason": None,
    }
