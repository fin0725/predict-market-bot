"""Validators for the JSON contracts between Claude and routine_finish.py.

The fundamental guarantee these tests protect: garbage in → hard reject
before any side-effect (no partial execute.py, no half-written failure_log).
"""
import pytest

from scripts.routine_schemas import validate_predictions, validate_lessons


def _valid_pred():
    return {
        "market_id": "mkt_001",
        "question": "Will X happen?",
        "p_model": 0.67,
        "p_market": 0.49,
        "edge": 0.18,
        "side": "YES",
        "confidence": "HIGH",
        "reasoning": {
            "base_rate": "base",
            "key_evidence_for": ["a"],
            "key_evidence_against": [],
            "crowd_signal": "crowd",
            "bias_check": "bias",
            "final_reasoning": "tl;dr",
        },
        "sources_used": 12,
        "skip_trade": False,
        "skip_reason": None,
    }


def test_validate_predictions_accepts_valid_array():
    errors = validate_predictions([_valid_pred()])
    assert errors == []


def test_validate_predictions_accepts_empty_array():
    assert validate_predictions([]) == []
