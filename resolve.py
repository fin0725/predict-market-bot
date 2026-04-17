"""
=============================================================
  PolyBot — Auto Resolver
=============================================================
  Automatically checks Manifold Markets API for any open
  predictions in calibration.json that have now resolved.

  For each resolved market it finds:
    - Maps resolution (YES/NO) to outcome (1/0)
    - Calls resolve_prediction() to update calibration log
    - Calculates Brier Score for that prediction
    - Prints an updated calibration report

  Run standalone:  python resolve.py
  Schedule daily:  add to cron or use schedule.py

  No API key needed — Manifold public API is free.
=============================================================
"""

import sys
import os
import json
import requests
from datetime import datetime, timezone
from typing import List, Dict, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))

from calibration import resolve_prediction, print_stats, _load_log

API_BASE    = "https://api.manifold.markets/v0"
CALIBRATION = "logs/calibration.json"


# ─────────────────────────────────────────────
#  API
# ─────────────────────────────────────────────

def fetch_market(market_id: str) -> Optional[Dict]:
    """
    Fetch a single market from Manifold by ID.
    Returns None if the request fails.
    """
    url = f"{API_BASE}/market/{market_id}"
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.RequestException as e:
        print(f"  [ERROR] Could not fetch market {market_id}: {e}")
        return None


def parse_outcome(market: Dict) -> Optional[int]:
    """
    Convert Manifold resolution to a binary outcome.

      YES      → 1
      NO       → 0
      MKT      → round resolutionProbability (e.g. 0.82 → 1, 0.3 → 0)
      CANCEL   → None (skip — voided market, don't score)
      N/A      → None (not resolved yet)

    Returns 1, 0, or None.
    """
    if not market.get("isResolved"):
        return None

    resolution = market.get("resolution", "").upper()

    if resolution == "YES":
        return 1
    elif resolution == "NO":
        return 0
    elif resolution == "MKT":
        # Probabilistic resolution — round to nearest binary outcome
        prob = market.get("resolutionProbability", 0.5)
        return 1 if prob >= 0.5 else 0
    elif resolution == "CANCEL":
        # Market was cancelled — no meaningful outcome to score
        return None
    else:
        return None


# ─────────────────────────────────────────────
#  MAIN RESOLUTION LOOP
# ─────────────────────────────────────────────

def run_resolve():
    print(f"\n{'='*60}")
    print(f"  POLYBOT — Auto Resolver")
    print(f"  Time : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}\n")

    # ── 1. Load open predictions ──────────────────────────────
    records = _load_log()
    open_preds = [r for r in records if r.get("outcome") is None]

    if not open_preds:
        print("[RESOLVE] No open predictions to check.")
        print_stats()
        return

    print(f"[RESOLVE] Checking {len(open_preds)} open predictions...\n")

    # ── 2. Check each market via API ──────────────────────────
    newly_resolved = []
    skipped        = []
    still_open     = []

    for pred in open_preds:
        market_id = pred["market_id"]
        question  = pred["question"][:55]

        print(f"  Checking: {question}")
        market = fetch_market(market_id)

        if market is None:
            skipped.append(pred)
            continue

        outcome = parse_outcome(market)

        if outcome is None:
            resolution = market.get("resolution", "")
            if market.get("isResolved") and resolution == "CANCEL":
                print(f"  [CANCEL] Market was cancelled — skipping scoring")
                skipped.append(pred)
            else:
                print(f"  [OPEN]   Not resolved yet")
                still_open.append(pred)
            continue

        # ── 3. Resolve and score ──────────────────────────────
        result = resolve_prediction(market_id, outcome)
        if result:
            newly_resolved.append(result)

    # ── 4. Report ─────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"  RESOLUTION SUMMARY")
    print(f"{'='*60}")
    print(f"  Newly resolved : {len(newly_resolved)}")
    print(f"  Still open     : {len(still_open)}")
    print(f"  Skipped/errors : {len(skipped)}")

    if newly_resolved:
        print(f"\n  Results:")
        for r in newly_resolved:
            outcome_str = "YES" if r["outcome"] == 1 else "NO"
            correct_str = "✅" if r.get("correct") else "❌"
            print(f"    {correct_str} [{outcome_str}] Brier: {r['brier_score']}  "
                  f"— {r['question'][:50]}")

    # ── 5. Updated calibration stats ──────────────────────────
    print()
    print_stats()


if __name__ == "__main__":
    run_resolve()
