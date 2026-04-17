"""
=============================================================
  PolyBot — Step 4: Risk Validation & Paper Trade Execution
=============================================================
  Takes predictions from Step 3 (predict.py) and:
    1. Loads the current portfolio state (bankroll, positions, etc.)
    2. Runs every signal through the risk validator
    3. If approved — logs the paper trade and updates portfolio
    4. If blocked  — logs the reason and skips
    5. Prints a clean execution report

  Run standalone:  python execute.py
  Or import:       from execute import run_execution
=============================================================
"""

import sys
import os
import json
from datetime import datetime, timezone
from typing import List, Dict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))

from validate_risk import TradeProposal, check_trade, print_risk_report

# ─────────────────────────────────────────────
#  PATHS
# ─────────────────────────────────────────────
PREDICTIONS_PATH  = "logs/predictions.json"
PORTFOLIO_PATH    = "logs/portfolio.json"
TRADE_LOG_PATH    = "logs/paper_trades.json"

# ─────────────────────────────────────────────
#  DEFAULT PORTFOLIO STATE
# ─────────────────────────────────────────────
DEFAULT_PORTFOLIO = {
    "bankroll"        : 10_000.0,   # Starting paper bankroll
    "peak_bankroll"   : 10_000.0,   # Highest bankroll ever reached
    "daily_loss"      : 0.0,        # Losses today (resets each day)
    "last_reset_date" : "",         # Date of last daily loss reset
    "current_exposure": 0.0,        # Total open position value
    "open_positions"  : [],         # List of currently open trades
    "closed_positions": [],         # Completed trades (for P&L tracking)
}


# ─────────────────────────────────────────────
#  PORTFOLIO HELPERS
# ─────────────────────────────────────────────

def load_portfolio() -> Dict:
    """Load portfolio state from disk, or create a fresh one."""
    if os.path.exists(PORTFOLIO_PATH):
        with open(PORTFOLIO_PATH, "r") as f:
            return json.load(f)
    print("[PORTFOLIO] No portfolio found — starting fresh with default settings.")
    return DEFAULT_PORTFOLIO.copy()


def save_portfolio(portfolio: Dict):
    """Persist portfolio state to disk."""
    os.makedirs("logs", exist_ok=True)
    with open(PORTFOLIO_PATH, "w") as f:
        json.dump(portfolio, f, indent=2, default=str)


def reset_daily_loss_if_new_day(portfolio: Dict) -> Dict:
    """Reset the daily loss counter if it's a new day."""
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if portfolio.get("last_reset_date") != today:
        portfolio["daily_loss"]       = 0.0
        portfolio["last_reset_date"]  = today
        print(f"[PORTFOLIO] New day ({today}) — daily loss counter reset.")
    return portfolio


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


# ─────────────────────────────────────────────
#  TRADE LOGGING
# ─────────────────────────────────────────────

def load_trade_log() -> List[Dict]:
    """Load existing paper trade log."""
    if os.path.exists(TRADE_LOG_PATH):
        with open(TRADE_LOG_PATH, "r") as f:
            return json.load(f)
    return []


def save_trade_log(trades: List[Dict]):
    os.makedirs("logs", exist_ok=True)
    with open(TRADE_LOG_PATH, "w") as f:
        json.dump(trades, f, indent=2, default=str)


# ─────────────────────────────────────────────
#  EXECUTION ENGINE
# ─────────────────────────────────────────────

def execute_prediction(prediction: Dict, portfolio: Dict, trade_log: List[Dict]) -> Dict:
    """
    Run a single prediction through risk validation.
    If approved, log the paper trade and update portfolio.

    Returns the updated portfolio.
    """
    question  = prediction.get("question", "Unknown")
    market_id = prediction.get("market_id", "unknown")
    p_model   = prediction.get("p_model", 0.5)
    p_market  = prediction.get("p_market", 0.5)
    edge      = prediction.get("edge", 0.0)
    should_trade = prediction.get("should_trade", False)

    print(f"\n{'─'*60}")
    print(f"  EXECUTING: {question[:55]}")
    print(f"  Signal   : {prediction.get('signal', 'N/A')}")

    # ── Skip if predict.py already said no signal ─────────────
    if not should_trade:
        print(f"  [SKIP] No trade signal from predict.py — skipping risk check.")
        return portfolio

    # ── Skip if already have an open position on this market ──
    already_open = any(p["market_id"] == market_id for p in portfolio["open_positions"])
    if already_open:
        print(f"  [SKIP] Already have an open position on market {market_id} — skipping duplicate.")
        return portfolio

    # ── Determine side ────────────────────────────────────────
    side = "YES" if edge > 0 else "NO"

    # ── Build proposal ────────────────────────────────────────
    proposal = TradeProposal(
        market_id         = market_id,
        question          = question,
        p_model           = p_model,
        p_market          = p_market,
        side              = side,
        bankroll          = portfolio["bankroll"],
        open_positions    = len(portfolio["open_positions"]),
        daily_loss        = portfolio["daily_loss"],
        current_exposure  = portfolio["current_exposure"],
        peak_bankroll     = portfolio["peak_bankroll"],
    )

    # ── Run risk checks ───────────────────────────────────────
    result = check_trade(proposal)
    print_risk_report(proposal, result)

    # ── Log the outcome ───────────────────────────────────────
    trade_record = {
        "timestamp"     : now_utc(),
        "market_id"     : market_id,
        "question"      : question,
        "side"          : side,
        "p_model"       : p_model,
        "p_market"      : p_market,
        "edge"          : round(edge, 4),
        "approved"      : result.passed,
        "position_size" : result.position_size,
        "kelly_size"    : result.kelly_size,
        "expected_value": result.expected_value,
        "failures"      : result.failures,
        "warnings"      : result.warnings,
        "status"        : "OPEN" if result.passed else "BLOCKED",
        "outcome"       : None,   # Filled in when market resolves
        "pnl"           : None,
    }
    trade_log.append(trade_record)

    # ── Update portfolio if approved ──────────────────────────
    if result.passed:
        portfolio["current_exposure"] += result.position_size
        portfolio["open_positions"].append({
            "market_id"     : market_id,
            "question"      : question,
            "side"          : side,
            "size"          : result.position_size,
            "p_model"       : p_model,
            "p_market"      : p_market,
            "entered_at"    : now_utc(),
        })
        print(f"  [PLACED] Paper trade: {side} | Size: {result.position_size} | "
              f"Exposure now: {round(portfolio['current_exposure'], 2)}")

    return portfolio


# ─────────────────────────────────────────────
#  REPORT
# ─────────────────────────────────────────────

def print_execution_report(trade_log: List[Dict], portfolio: Dict):
    """Print a summary of this execution run."""
    run_trades  = [t for t in trade_log if t.get("status") in ("OPEN", "BLOCKED")]
    approved    = [t for t in run_trades if t["approved"]]
    blocked     = [t for t in run_trades if not t["approved"]]

    print(f"\n{'='*60}")
    print(f"  POLYBOT EXECUTION REPORT — {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}")
    print(f"  Trades approved : {len(approved)}")
    print(f"  Trades blocked  : {len(blocked)}")
    print(f"  Bankroll        : {portfolio['bankroll']}")
    print(f"  Open positions  : {len(portfolio['open_positions'])}")
    print(f"  Total exposure  : {round(portfolio['current_exposure'], 2)}")
    print(f"  Daily loss      : {portfolio['daily_loss']}")
    print(f"{'='*60}")

    if approved:
        print("\n  ✅ APPROVED TRADES:")
        for t in approved:
            print(f"    #{t['market_id']} | {t['side']} | Size: {t['position_size']} | "
                  f"Edge: {round(t['edge']*100,1)}% | EV: {t['expected_value']}")

    if blocked:
        print("\n  ❌ BLOCKED TRADES:")
        for t in blocked:
            reasons = " | ".join(t["failures"])
            print(f"    #{t['market_id']} → {reasons}")

    print()


# ─────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────

def run_execution():
    print(f"\n{'='*60}")
    print(f"  POLYBOT — Step 4: Execution")
    print(f"  Mode : Paper Trading (no real money)")
    print(f"  Time : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*60}\n")

    # ── 1. Load predictions ───────────────────────────────────
    if not os.path.exists(PREDICTIONS_PATH):
        print("[ERROR] No predictions found. Run predict.py first.")
        return

    with open(PREDICTIONS_PATH, "r") as f:
        predictions = json.load(f)
    print(f"[EXECUTE] Loaded {len(predictions)} predictions from predict.py output")

    # ── 2. Load portfolio and trade log ───────────────────────
    portfolio  = load_portfolio()
    portfolio  = reset_daily_loss_if_new_day(portfolio)
    trade_log  = load_trade_log()

    # ── 3. Process each prediction ────────────────────────────
    for prediction in predictions:
        portfolio = execute_prediction(prediction, portfolio, trade_log)

    # ── 4. Save state ─────────────────────────────────────────
    save_portfolio(portfolio)
    save_trade_log(trade_log)
    print(f"\n[LOG] Portfolio and trade log saved.")

    # ── 5. Report ─────────────────────────────────────────────
    print_execution_report(trade_log, portfolio)


if __name__ == "__main__":
    run_execution()
