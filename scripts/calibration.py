"""
Brier Score Calibration Tracker
─────────────────────────────────
Logs every prediction and calculates Brier Score after each market resolves.

Brier Score = (1/n) * Σ(p_predicted - outcome)²
  - Range: 0 to 1. Lower is better.
  - A random guesser scores ~0.25
  - A well-calibrated model should score below 0.20
  - Target: < 0.15 for a strong prediction edge

Usage:
  log_prediction(...)    → call after each prediction
  resolve_prediction(...) → call after a market resolves
  get_stats()            → get your running performance stats
"""

import json
import os
from datetime import datetime, timezone
from typing import Dict, List, Optional

CALIBRATION_LOG = "logs/calibration.json"


def _load_log() -> List[Dict]:
    """Load the calibration log from disk."""
    if not os.path.exists(CALIBRATION_LOG):
        return []
    with open(CALIBRATION_LOG, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_log(records: List[Dict]):
    """Save the calibration log to disk."""
    os.makedirs("logs", exist_ok=True)
    with open(CALIBRATION_LOG, "w", encoding="utf-8") as f:
        json.dump(records, f, indent=2)


def log_prediction(
    market_id   : str,
    question    : str,
    p_model     : float,
    p_market    : float,
    edge        : float,
    side        : Optional[str],
    confidence  : str,
) -> Dict:
    """
    Record a new prediction before we know the outcome.

    Deduplication rules (snapshot approach):
      - If this market_id already has an open (unresolved) prediction,
        skip it — we keep the original snapshot for honest Brier scoring.
      - If p_model has shifted by more than 5% since last logged,
        update the existing record's p_model and mark it as revised.
      - Only add a new record if no open prediction exists for this market.
    """
    records   = _load_log()
    THRESHOLD = 0.05   # 5% shift triggers an update

    # Check for an existing open prediction for this market
    existing = next(
        (r for r in records
         if r["market_id"] == market_id and r["outcome"] is None),
        None
    )

    if existing:
        shift = abs(existing["p_model"] - p_model)
        if shift >= THRESHOLD:
            # Meaningful change — update the existing record
            existing["p_model"]      = p_model
            existing["p_market"]     = p_market
            existing["edge"]         = edge
            existing["confidence"]   = confidence
            existing["last_updated"] = datetime.now(timezone.utc).isoformat()
            _save_log(records)
            print(f"  [CALIBRATION] Updated prediction ({shift*100:.1f}% shift): {question[:50]}")
            return existing
        else:
            # No meaningful change — skip to avoid duplicates
            print(f"  [CALIBRATION] Skipped duplicate (shift < {THRESHOLD*100:.0f}%): {question[:50]}")
            return existing

    # No existing record — log fresh prediction
    record = {
        "market_id"   : market_id,
        "question"    : question[:100],
        "p_model"     : p_model,
        "p_market"    : p_market,
        "edge"        : edge,
        "side"        : side,
        "confidence"  : confidence,
        "predicted_at": datetime.now(timezone.utc).isoformat(),
        "last_updated": None,
        "outcome"     : None,
        "brier_score" : None,
        "correct"     : None,
        "resolved_at" : None,
    }
    records.append(record)
    _save_log(records)
    print(f"  [CALIBRATION] Prediction logged for: {question[:50]}")
    return record


def resolve_prediction(market_id: str, outcome: int) -> Optional[Dict]:
    """
    Update a prediction with the actual outcome once the market resolves.

    outcome: 1 = YES resolved, 0 = NO resolved

    Automatically calculates Brier Score for this prediction.
    """
    records = _load_log()
    updated = None

    for record in records:
        if record["market_id"] == market_id and record["outcome"] is None:
            brier = round((record["p_model"] - outcome) ** 2, 4)
            record["outcome"]     = outcome
            record["brier_score"] = brier
            record["resolved_at"] = datetime.now(timezone.utc).isoformat()

            # Was the directional bet correct?
            if record["side"] == "YES":
                record["correct"] = outcome == 1
            elif record["side"] == "NO":
                record["correct"] = outcome == 0
            else:
                record["correct"] = None

            updated = record
            break

    if updated:
        _save_log(records)
        print(f"  [CALIBRATION] Resolved: {updated['question'][:50]}")
        print(f"                Outcome: {'YES' if outcome else 'NO'}  "
              f"Brier: {updated['brier_score']}  "
              f"Correct: {updated['correct']}")
    else:
        print(f"  [CALIBRATION] No open prediction found for market {market_id}")

    return updated


def get_stats() -> Dict:
    """
    Calculate running performance statistics across all resolved predictions.
    """
    records  = _load_log()
    resolved = [r for r in records if r["outcome"] is not None]
    traded   = [r for r in resolved if r["side"] is not None]
    correct  = [r for r in traded   if r.get("correct")]

    if not resolved:
        return {
            "total_predictions" : len(records),
            "resolved"          : 0,
            "brier_score"       : None,
            "win_rate"          : None,
            "message"           : "No resolved predictions yet. Keep logging!",
        }

    brier_scores = [r["brier_score"] for r in resolved if r["brier_score"] is not None]
    avg_brier    = round(sum(brier_scores) / len(brier_scores), 4) if brier_scores else None
    win_rate     = round(len(correct) / len(traded), 3) if traded else None

    # Calibration assessment
    if avg_brier is None:
        assessment = "Not enough data"
    elif avg_brier < 0.15:
        assessment = "🟢 Excellent — strong prediction edge"
    elif avg_brier < 0.20:
        assessment = "🟡 Good — above random baseline"
    elif avg_brier < 0.25:
        assessment = "🟠 Fair — barely better than random"
    else:
        assessment = "🔴 Poor — model needs improvement"

    return {
        "total_predictions": len(records),
        "resolved"         : len(resolved),
        "traded"           : len(traded),
        "wins"             : len(correct),
        "brier_score"      : avg_brier,
        "win_rate"         : win_rate,
        "assessment"       : assessment,
        "target_brier"     : 0.15,
        "target_win_rate"  : 0.60,
    }


def print_stats():
    """Print a formatted calibration report to the terminal."""
    stats = get_stats()
    print(f"\n  ┌─ CALIBRATION REPORT ──────────────────────────┐")
    print(f"  │ Total predictions : {stats['total_predictions']}")
    print(f"  │ Resolved          : {stats['resolved']}")
    print(f"  │ Traded            : {stats.get('traded', 0)}")
    win_rate_str = f"{round(stats['win_rate']*100,1)}%" if stats['win_rate'] else 'N/A'
    print(f"  │ Win rate          : {win_rate_str}  (target: 60%+)")
    print(f"  │ Brier Score       : {stats['brier_score']}  (target: < 0.15)")
    print(f"  │ Assessment        : {stats.get('assessment', 'N/A')}")
    print(f"  └───────────────────────────────────────────────┘\n")
