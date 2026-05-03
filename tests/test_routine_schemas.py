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


def test_missing_required_field_is_reported():
    p = _valid_pred()
    del p["p_model"]
    errors = validate_predictions([p])
    assert any("p_model" in e for e in errors)


def test_wrong_type_reports_field():
    p = _valid_pred()
    p["p_model"] = "high"
    errors = validate_predictions([p])
    assert any("p_model" in e for e in errors)


def test_p_model_out_of_range_rejected():
    p = _valid_pred()
    p["p_model"] = 1.05
    errors = validate_predictions([p])
    assert any("p_model" in e and "range" in e.lower() for e in errors)


def test_p_model_at_zero_rejected():
    p = _valid_pred()
    p["p_model"] = 0.0
    assert any("p_model" in e for e in validate_predictions([p]))


def test_p_model_near_certain_accepted():
    # Near-certain markets (e.g. "movie grosses $X opening weekend"
    # already at 1% YES) need room for sub-1% / >99% model estimates.
    # Cromwell's rule still bars exact 0/1.
    for pm in (0.005, 0.995, 0.001, 0.999):
        p = _valid_pred()
        p["p_model"] = pm
        assert validate_predictions([p]) == [], f"p_model={pm} should be valid"


def test_invalid_side_rejected():
    p = _valid_pred()
    p["side"] = "MAYBE"
    assert any("side" in e for e in validate_predictions([p]))


def test_invalid_confidence_rejected():
    p = _valid_pred()
    p["confidence"] = "KINDA"
    assert any("confidence" in e for e in validate_predictions([p]))


def test_reasoning_missing_subfield_rejected():
    p = _valid_pred()
    del p["reasoning"]["crowd_signal"]
    assert any("crowd_signal" in e for e in validate_predictions([p]))


def test_key_evidence_for_as_string_rejected():
    p = _valid_pred()
    p["reasoning"]["key_evidence_for"] = "a single long sentence, not a list"
    errors = validate_predictions([p])
    assert any("key_evidence_for" in e and "list" in e for e in errors)


def test_key_evidence_against_as_string_rejected():
    p = _valid_pred()
    p["reasoning"]["key_evidence_against"] = "also a string"
    errors = validate_predictions([p])
    assert any("key_evidence_against" in e and "list" in e for e in errors)


def test_key_evidence_non_string_items_rejected():
    p = _valid_pred()
    p["reasoning"]["key_evidence_for"] = ["ok", 42, ""]
    errors = validate_predictions([p])
    assert any("key_evidence_for[1]" in e and "string" in e for e in errors)
    assert any("key_evidence_for[2]" in e and "non-empty" in e for e in errors)


def test_key_evidence_empty_list_allowed():
    p = _valid_pred()
    p["reasoning"]["key_evidence_for"] = []
    p["reasoning"]["key_evidence_against"] = []
    assert validate_predictions([p]) == []


def test_skip_trade_true_requires_skip_reason():
    p = _valid_pred()
    p["skip_trade"] = True
    p["skip_reason"] = None
    assert any("skip_reason" in e for e in validate_predictions([p]))


def test_skip_trade_true_with_reason_ok():
    p = _valid_pred()
    p["skip_trade"] = True
    p["skip_reason"] = "Only 4 sources"
    assert validate_predictions([p]) == []


def test_extra_unknown_keys_allowed():
    p = _valid_pred()
    p["future_claude_field"] = "something"
    assert validate_predictions([p]) == []


def test_non_list_root_rejected():
    assert validate_predictions({"not": "a list"})


def _valid_lesson():
    return {
        "market_id": "mkt_001",
        "date": "2026-04-21",
        "question": "Will X happen?",
        "predicted": 0.70,
        "outcome": 0,
        "loss": 5.0,
        "category": "overconfidence",
        "lesson": "We weighted Reddit too heavily.",
    }


def test_validate_lessons_accepts_valid():
    assert validate_lessons([_valid_lesson()]) == []


def test_validate_lessons_accepts_empty():
    assert validate_lessons([]) == []


def test_lesson_missing_field_rejected():
    ls = _valid_lesson()
    del ls["lesson"]
    assert any("lesson" in e for e in validate_lessons([ls]))


def test_lesson_outcome_out_of_range_rejected():
    ls = _valid_lesson()
    ls["outcome"] = 2
    assert any("outcome" in e for e in validate_lessons([ls]))


def test_lesson_wrong_type_rejected():
    ls = _valid_lesson()
    ls["predicted"] = "high"
    assert any("predicted" in e for e in validate_lessons([ls]))


def test_lessons_non_list_rejected():
    assert validate_lessons({"foo": "bar"})
