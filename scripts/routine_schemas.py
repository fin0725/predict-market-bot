"""JSON-schema validators for the contract between Claude-in-cloud and
routine_finish.py. Errors are returned as a list of strings — empty list
means valid. Philosophy: reject missing/wrong-typed required fields, allow
unknown extras (forward compatibility)."""
from __future__ import annotations

from typing import Any, List

_PRED_REQUIRED_FIELDS = {
    "market_id": str,
    "question": str,
    "p_model": float,
    "p_market": float,
    "edge": float,
    "side": str,
    "confidence": str,
    "reasoning": dict,
    "sources_used": int,
    "skip_trade": bool,
}

_REASONING_REQUIRED = {"base_rate", "key_evidence_for", "key_evidence_against",
                       "crowd_signal", "bias_check", "final_reasoning"}

_VALID_SIDES = {"YES", "NO"}
_VALID_CONFIDENCE = {"VERY_LOW", "LOW", "MEDIUM", "HIGH"}


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def validate_predictions(obj: Any) -> List[str]:
    """Validate an array of prediction objects. Returns list of error strings."""
    errors: List[str] = []
    if not isinstance(obj, list):
        return [f"predictions root: expected list, got {type(obj).__name__}"]
    for i, pred in enumerate(obj):
        if not isinstance(pred, dict):
            errors.append(f"preds[{i}]: expected object, got {type(pred).__name__}")
            continue
        errors.extend(_validate_pred(pred, i))
    return errors


def _validate_pred(pred: dict, i: int) -> List[str]:
    out: List[str] = []
    for field, typ in _PRED_REQUIRED_FIELDS.items():
        if field not in pred:
            out.append(f"preds[{i}]: missing required field '{field}'")
            continue
        val = pred[field]
        if typ is float and _is_number(val):
            continue
        if not isinstance(val, typ):
            out.append(f"preds[{i}].{field}: expected {typ.__name__}, got {type(val).__name__}")
    return out


def validate_lessons(obj: Any) -> List[str]:
    """Placeholder — filled in by later task."""
    return []
