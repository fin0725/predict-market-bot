"""
Calibration tracking against the v2 logging schema.

Schema:
  predictions.jsonl — one JSON per line, fields:
    market_id, question, p_model, p_market, edge, side, confidence,
    sources_used, skip_trade, logged_at, outcome (None until resolved),
    brier_component (None until resolved)
"""
import json
import os
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

from scripts.log_paths import (
    predictions_path,
    performance_md_path,
    ensure_current_month_dir,
    current_month_dir,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iter_all_prediction_files() -> Iterable[str]:
    """Yield every predictions.jsonl path across all month folders."""
    state_root = current_month_dir().split("/")[0]
    if not os.path.isdir(state_root):
        return
    for entry in sorted(os.listdir(state_root)):
        path = os.path.join(state_root, entry, "predictions.jsonl")
        if os.path.exists(path):
            yield path


def _read_jsonl(path: str) -> List[Dict]:
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _write_jsonl(path: str, rows: List[Dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")
    os.replace(tmp, path)


def log_prediction(pred: Dict) -> None:
    """Append a prediction to the current month's predictions.jsonl, dedup by open market_id."""
    ensure_current_month_dir()
    path = predictions_path()
    rows = _read_jsonl(path)

    # Dedup: if any open (unresolved) row exists for this market_id, do not append.
    for r in rows:
        if r.get("market_id") == pred["market_id"] and r.get("outcome") is None:
            return

    enriched = dict(pred)
    enriched.setdefault("logged_at", _utc_now())
    enriched.setdefault("outcome", None)
    enriched.setdefault("brier_component", None)
    rows.append(enriched)
    _write_jsonl(path, rows)


def record_resolution(market_id: str, outcome: int) -> Optional[Dict]:
    """
    Find the open prediction for market_id (across all month folders) and write outcome + Brier.
    Returns the updated row, or None if no open prediction was found.
    """
    for path in _iter_all_prediction_files():
        rows = _read_jsonl(path)
        changed = False
        updated_row = None
        for r in rows:
            if r.get("market_id") == market_id and r.get("outcome") is None:
                r["outcome"] = outcome
                r["brier_component"] = (r["p_model"] - outcome) ** 2
                r["resolved_at"] = _utc_now()
                changed = True
                updated_row = r
        if changed:
            _write_jsonl(path, rows)
            return updated_row
    return None


def _is_valid_calibration_sample(r: Dict) -> bool:
    """A prediction counts toward calibration metrics if Claude made a real
    probability commit — regardless of whether the bot actually traded.

    This includes skip_trade=true predictions where the skip was a trade-rule
    decision (edge too small, already held, cooldown) rather than a data
    problem ("hyper-personal, 0 sources, I'm guessing").

    Rule: accept if confidence is not VERY_LOW. Claude's own `confidence`
    field is the canonical signal for whether p_model is a real commit; when
    Claude writes VERY_LOW it's explicitly flagging the probability as a
    guess (typically paired with sources_used=0 and a "can't research" skip
    reason). Any other confidence level (LOW / MEDIUM / HIGH) means Claude
    stands behind the number, which is exactly the signal calibration needs.
    """
    return r.get("confidence", "").upper() != "VERY_LOW"


def compute_metrics() -> Dict:
    """Aggregate metrics across all months.

    Includes skip_trade=true predictions in the calibration sample when they
    represent a real probability commit (see _is_valid_calibration_sample).
    Before 2026-04-19 this excluded all skipped predictions — throwing out
    valid calibration signal from "edge too small" and "already held" skips.
    """
    resolved = []
    open_count = 0
    skipped_count = 0
    for path in _iter_all_prediction_files():
        for r in _read_jsonl(path):
            if r.get("skip_trade"):
                skipped_count += 1
                # Skipped predictions may still be valid calibration samples
                # if the skip was about the trade rule, not the probability.
                if not _is_valid_calibration_sample(r):
                    continue
                if r.get("outcome") is None:
                    continue
                resolved.append(r)
                continue
            if r.get("outcome") is None:
                open_count += 1
                continue
            resolved.append(r)

    if not resolved:
        return {
            "resolved_count": 0,
            "win_rate": 0.0,
            "brier_score": None,
            "open_count": open_count,
            "skipped_count": skipped_count,
            "generated_at": _utc_now(),
        }

    wins = sum(
        1 for r in resolved
        if (r["side"] == "YES" and r["outcome"] == 1)
        or (r["side"] == "NO" and r["outcome"] == 0)
    )
    brier = sum(r["brier_component"] for r in resolved) / len(resolved)
    return {
        "resolved_count": len(resolved),
        "win_rate": wins / len(resolved),
        "brier_score": brier,
        "open_count": open_count,
        "skipped_count": skipped_count,
        "generated_at": _utc_now(),
    }


def write_performance_md(metrics: Dict) -> None:
    """Render a human-readable Markdown summary of metrics."""
    os.makedirs(os.path.dirname(performance_md_path()) or ".", exist_ok=True)
    brier = metrics.get("brier_score")
    if brier is not None:
        brier_line = f"- Brier Score: **{brier:.4f}**\n"
    else:
        brier_line = "- Brier Score: _no resolved predictions yet_\n"
    body = (
        "# PolyBot Performance\n\n"
        f"_Generated: {metrics['generated_at']}_\n\n"
        f"- Resolved predictions: **{metrics['resolved_count']}**\n"
        f"- Win rate: **{metrics['win_rate'] * 100:.1f}%**\n"
        + brier_line
        + f"- Open predictions: **{metrics['open_count']}**\n"
        f"- Skipped predictions: **{metrics['skipped_count']}**\n"
    )
    with open(performance_md_path(), "w", encoding="utf-8") as f:
        f.write(body)
