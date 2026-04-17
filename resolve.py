"""
=============================================================
  PolyBot v2 — Auto Resolver
=============================================================
  Daily job that:
    1. Reads open predictions across all month folders
    2. For each, fetches live status from Manifold API
    3. If resolved: writes outcome via record_resolution()
    4. Removes from active_positions registry (with cooldown)
    5. If predicted-vs-actual delta > 0.20, enqueues a post-mortem stub
       to logs/pending_postmortems.jsonl (consumed by next skill run)
=============================================================
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Dict, List, Optional

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))

from scripts.calibration import (
    record_resolution,
    compute_metrics,
    write_performance_md,
    _iter_all_prediction_files,
    _read_jsonl,
)
from scripts.log_paths import pending_postmortems_path
import position_registry
import bankroll

API_BASE = "https://api.manifold.markets/v0"
POSTMORTEM_DELTA_THRESHOLD = 0.20


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def fetch_market(market_id: str) -> Optional[Dict]:
    try:
        resp = requests.get(f"{API_BASE}/market/{market_id}", timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"[ERROR] Could not fetch market {market_id}: {e}")
        return None


def parse_outcome(market: Dict) -> Optional[int]:
    if not market.get("isResolved"):
        return None
    resolution = market.get("resolution", "").upper()
    if resolution == "YES":
        return 1
    if resolution == "NO":
        return 0
    if resolution == "MKT":
        prob = market.get("resolutionProbability", 0.5)
        return 1 if prob >= 0.5 else 0
    return None   # CANCEL / unknown


def _iter_open_predictions() -> List[Dict]:
    out = []
    for path in _iter_all_prediction_files():
        for r in _read_jsonl(path):
            if r.get("outcome") is None and not r.get("skip_trade"):
                out.append(r)
    return out


def _enqueue_postmortem(prediction: Dict, outcome: int) -> None:
    os.makedirs(os.path.dirname(pending_postmortems_path()), exist_ok=True)
    stub = {
        "market_id": prediction["market_id"],
        "question": prediction["question"],
        "predicted": prediction["p_model"],
        "p_market_at_pred": prediction.get("p_market"),
        "actual": outcome,
        "delta": abs(prediction["p_model"] - outcome),
        "side": prediction["side"],
        "confidence": prediction.get("confidence"),
        "reasoning": prediction.get("reasoning"),
        "queued_at": _utc_now(),
    }
    with open(pending_postmortems_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(stub, default=str) + "\n")


def run_resolve() -> Dict:
    open_preds = _iter_open_predictions()
    newly_resolved = 0
    still_open = 0
    skipped = 0

    for pred in open_preds:
        market_id = pred["market_id"]
        market = fetch_market(market_id)
        if market is None:
            skipped += 1
            continue
        outcome = parse_outcome(market)
        if outcome is None:
            still_open += 1
            continue

        # Capture position size before removal so we can decrement exposure
        positions = position_registry.load_active_positions()
        held = positions.get(market_id)

        record_resolution(market_id, outcome)
        position_registry.remove_position(market_id, reason=f"resolved_{outcome}")
        newly_resolved += 1

        # Decrement exposure if we held this market
        if held is not None:
            state = bankroll.load_state()
            state["current_exposure"] = max(
                0.0, state["current_exposure"] - held.get("size", 0.0)
            )
            bankroll.save_state(state)

        # Queue post-mortem only when the trade direction was WRONG
        # AND the magnitude of error exceeds the threshold. A correct
        # but lukewarm call (e.g. p_model=0.55 -> YES) does not need a
        # post-mortem — calibration metrics already capture the noise.
        side = (pred.get("side") or "").upper()
        side_correct = (side == "YES" and outcome == 1) or (side == "NO" and outcome == 0)
        if not side_correct and abs(pred["p_model"] - outcome) > POSTMORTEM_DELTA_THRESHOLD:
            _enqueue_postmortem(pred, outcome)

    metrics = compute_metrics()
    write_performance_md(metrics)

    summary = {
        "newly_resolved": newly_resolved,
        "still_open": still_open,
        "skipped": skipped,
        "metrics": metrics,
    }
    print(json.dumps(summary, indent=2, default=str))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Resolve open predictions and update calibration.")
    parser.parse_args()
    run_resolve()


if __name__ == "__main__":
    main()
