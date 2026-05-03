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

_LESSON_REQUIRED_FIELDS = {
    "market_id": str,
    "date": str,
    "question": str,
    "predicted": float,
    "outcome": int,
    "loss": float,
    "category": str,
    "lesson": str,
}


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
        if typ is float:
            if not _is_number(val):
                out.append(f"preds[{i}].{field}: expected number, got {type(val).__name__}")
            continue
        if not isinstance(val, typ):
            out.append(f"preds[{i}].{field}: expected {typ.__name__}, got {type(val).__name__}")

    # Range + enum checks run only if the required field was present
    if _is_number(pred.get("p_model")):
        pm = pred["p_model"]
        if not (0.001 <= pm <= 0.999):
            out.append(f"preds[{i}].p_model={pm} out of range [0.001, 0.999]")
    if _is_number(pred.get("p_market")):
        pk = pred["p_market"]
        if not (0.0 <= pk <= 1.0):
            out.append(f"preds[{i}].p_market={pk} out of range [0.0, 1.0]")
    if isinstance(pred.get("side"), str) and pred["side"] not in _VALID_SIDES:
        out.append(f"preds[{i}].side={pred['side']!r} must be one of {sorted(_VALID_SIDES)}")
    if isinstance(pred.get("confidence"), str) and pred["confidence"] not in _VALID_CONFIDENCE:
        out.append(f"preds[{i}].confidence={pred['confidence']!r} must be one of {sorted(_VALID_CONFIDENCE)}")
    if isinstance(pred.get("reasoning"), dict):
        reasoning = pred["reasoning"]
        missing = _REASONING_REQUIRED - set(reasoning.keys())
        for m in sorted(missing):
            out.append(f"preds[{i}].reasoning: missing required subfield '{m}'")
        for field in ("key_evidence_for", "key_evidence_against"):
            if field not in reasoning:
                continue
            val = reasoning[field]
            if not isinstance(val, list):
                out.append(
                    f"preds[{i}].reasoning.{field}: expected list of strings, "
                    f"got {type(val).__name__}"
                )
                continue
            for j, item in enumerate(val):
                if not isinstance(item, str):
                    out.append(
                        f"preds[{i}].reasoning.{field}[{j}]: expected string, "
                        f"got {type(item).__name__}"
                    )
                elif not item.strip():
                    out.append(f"preds[{i}].reasoning.{field}[{j}]: must be non-empty")
    # skip_reason conditional requirement
    if pred.get("skip_trade") is True:
        sr = pred.get("skip_reason")
        if not isinstance(sr, str) or not sr.strip():
            out.append(f"preds[{i}]: skip_trade=true requires non-empty skip_reason")
    return out


def validate_lessons(obj: Any) -> List[str]:
    """Validate an array of lesson objects. Returns list of error strings."""
    errors: List[str] = []
    if not isinstance(obj, list):
        return [f"lessons root: expected list, got {type(obj).__name__}"]
    for i, lesson in enumerate(obj):
        if not isinstance(lesson, dict):
            errors.append(f"lessons[{i}]: expected object, got {type(lesson).__name__}")
            continue
        errors.extend(_validate_lesson(lesson, i))
    return errors


def _validate_lesson(lesson: dict, i: int) -> List[str]:
    out: List[str] = []
    for field, typ in _LESSON_REQUIRED_FIELDS.items():
        if field not in lesson:
            out.append(f"lessons[{i}]: missing required field '{field}'")
            continue
        val = lesson[field]
        if typ is float:
            if not _is_number(val):
                out.append(f"lessons[{i}].{field}: expected number, got {type(val).__name__}")
            continue
        if typ is int and isinstance(val, bool):
            out.append(f"lessons[{i}].{field}: expected int, got bool")
            continue
        if not isinstance(val, typ):
            out.append(f"lessons[{i}].{field}: expected {typ.__name__}, got {type(val).__name__}")
    if isinstance(lesson.get("outcome"), int) and not isinstance(lesson["outcome"], bool):
        if lesson["outcome"] not in (0, 1):
            out.append(f"lessons[{i}].outcome={lesson['outcome']} must be 0 or 1")
    return out
