"""
=============================================================
  PolyBot — Master Orchestrator
=============================================================
  Runs the full 5-step pipeline in one command:

    Step 1 → scanner.py   — Find tradeable markets
    Step 2 → research.py  — Gather news & sentiment
    Step 3 → predict.py   — Estimate true probability
    Step 4 → execute.py   — Risk check & paper trade
    Step 5 → resolve.py   — Auto-resolve closed markets
             compound.py  — Post-mortem & learn from losses

  Usage:
    python run.py            — full pipeline (all steps)
    python run.py --dry-run  — scan + research + predict only
                               (skip execute, resolve, compound)

  Schedule every 15-30 minutes during active hours.
=============================================================
"""

import sys
import argparse
from datetime import datetime, timezone


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def section(title: str):
    print(f"\n{'='*62}")
    print(f"  {title}")
    print(f"  {now()}")
    print(f"{'='*62}\n")


def run_pipeline(dry_run: bool = False):
    section("POLYBOT — Full Pipeline Starting")

    # ── STEP 1: SCAN ──────────────────────────────────────────
    section("STEP 1 / 5 — Scan")
    try:
        from scanner import run_scan
        raw_markets = run_scan()
    except Exception as e:
        print(f"[ERROR] Scanner failed: {e}")
        print("[ABORT] Cannot continue without scan results.")
        return

    # ── STEP 2: RESEARCH ──────────────────────────────────────
    section("STEP 2 / 5 — Research")
    try:
        import json, os
        from research import research_batch

        scanner_output = "logs/latest_scan.json"
        if not os.path.exists(scanner_output):
            print("[ERROR] No scanner output found. Aborting research.")
            return

        with open(scanner_output) as f:
            data    = json.load(f)
            markets = data.get("top_markets", [])

        if not markets:
            print("[INFO] No markets passed scanner filters. Nothing to research.")
            return

        briefs = research_batch(markets, max_markets=10)

        if not briefs:
            print("[INFO] No research briefs produced.")
            return

    except Exception as e:
        print(f"[ERROR] Research failed: {e}")
        return

    # ── STEP 3: PREDICT ───────────────────────────────────────
    section("STEP 3 / 5 — Predict")
    try:
        from predict import predict_batch
        predictions = predict_batch(briefs)

        if not predictions:
            print("[INFO] No predictions produced.")
            return

    except Exception as e:
        print(f"[ERROR] Prediction failed: {e}")
        return

    # ── DRY RUN STOPS HERE ────────────────────────────────────
    if dry_run:
        section("DRY RUN COMPLETE — Steps 4-5 skipped")
        print("  Scan, research, and prediction finished.")
        print("  No trades placed. Run without --dry-run to execute.\n")
        return

    # ── STEP 4: EXECUTE ───────────────────────────────────────
    section("STEP 4 / 5 — Execute")
    try:
        from execute import run_execution
        run_execution()
    except Exception as e:
        print(f"[ERROR] Execution failed: {e}")
        # Don't abort — still run resolve + compound

    # ── STEP 5a: RESOLVE ──────────────────────────────────────
    section("STEP 5a / 5 — Resolve")
    try:
        from resolve import run_resolve
        run_resolve()
    except Exception as e:
        print(f"[ERROR] Resolver failed: {e}")

    # ── STEP 5b: COMPOUND ─────────────────────────────────────
    section("STEP 5b / 5 — Compound")
    try:
        from compound import run_compound
        run_compound()
    except Exception as e:
        print(f"[ERROR] Compound failed: {e}")

    # ── DONE ──────────────────────────────────────────────────
    section("PIPELINE COMPLETE")
    print("  All steps finished. Logs saved to /logs\n")
    print("  Next run: schedule every 15-30 minutes during active hours.")
    print("  To schedule: python schedule.py\n")


# ─────────────────────────────────────────────
#  ENTRY POINT
# ─────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="PolyBot — Run the full prediction market pipeline"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Scan, research, and predict only — skip execute, resolve, compound"
    )
    args = parser.parse_args()
    run_pipeline(dry_run=args.dry_run)
