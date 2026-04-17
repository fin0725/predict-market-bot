"""
=============================================================
  PolyBot — Step 5: Compound (Learn From Every Trade)
=============================================================
  Runs a post-mortem after every resolved trade cycle.

  Pipeline:
    1. Load resolved trades from paper_trades.json
    2. Load resolved predictions from calibration.json
    3. Calculate performance metrics
       (win rate, Sharpe ratio, max drawdown, profit factor)
    4. Classify every loss with a failure category
    5. Write lessons to references/failure_log.md
    6. Print a full performance report

  Run standalone:  python compound.py
  Schedule nightly via resolve.py or schedule.py

  Why this matters: A bot that doesn't learn is just gambling.
  Every loss should make the next prediction better.
=============================================================
"""

import sys
import os
import json
import math
from datetime import datetime, timezone
from typing import List, Dict, Optional, Tuple

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))
from calibration import _load_log, print_stats

# ─────────────────────────────────────────────
#  PATHS
# ─────────────────────────────────────────────
TRADES_PATH      = "logs/paper_trades.json"
PORTFOLIO_PATH   = "logs/portfolio.json"
FAILURE_LOG_PATH = "references/failure_log.md"


# ─────────────────────────────────────────────
#  LOAD DATA
# ─────────────────────────────────────────────

def load_trades() -> List[Dict]:
    if not os.path.exists(TRADES_PATH):
        return []
    with open(TRADES_PATH) as f:
        return json.load(f)


def load_portfolio() -> Dict:
    if not os.path.exists(PORTFOLIO_PATH):
        return {}
    with open(PORTFOLIO_PATH) as f:
        return json.load(f)


# ─────────────────────────────────────────────
#  FAILURE CLASSIFIER
# ─────────────────────────────────────────────

def classify_failure(trade: Dict, cal_record: Optional[Dict]) -> str:
    """
    Classify why a trade lost using deterministic rules.

    Categories:
      bad_prediction  — model p_model was far from actual outcome
      bad_timing      — model direction was right but edge was too thin
      bad_execution   — trade was blocked by risk checks but would have won
      external_shock  — sentiment was aligned but unexpected event changed outcome
    """
    edge      = abs(trade.get("edge", 0))
    p_model   = trade.get("p_model", 0.5)
    outcome   = cal_record.get("outcome") if cal_record else None
    brier     = cal_record.get("brier_score") if cal_record else None
    confidence = trade.get("confidence", "LOW") if trade else "LOW"

    # Bad prediction — model was confidently wrong (high brier score)
    if brier is not None and brier > 0.35:
        return "bad_prediction"

    # Bad timing — edge was marginal (between 4% and 8%)
    if edge < 0.08:
        return "bad_timing"

    # External shock — model confidence was HIGH but still lost
    if confidence == "HIGH" and outcome is not None:
        if (p_model > 0.5 and outcome == 0) or (p_model < 0.5 and outcome == 1):
            return "external_shock"

    # Default — treat as bad prediction
    return "bad_prediction"


# ─────────────────────────────────────────────
#  PERFORMANCE METRICS
# ─────────────────────────────────────────────

def compute_metrics(trades: List[Dict], cal_records: List[Dict]) -> Dict:
    """
    Calculate all performance metrics from resolved trades.

    Metrics:
      win_rate     — % of trades that were directionally correct
      profit_factor— gross profit / gross loss (target > 1.5)
      sharpe_ratio — risk-adjusted return (target > 2.0)
      max_drawdown — largest peak-to-trough decline (block if > 8%)
      brier_score  — from calibration log (target < 0.15)
    """
    resolved_trades = [t for t in trades if t.get("outcome") is not None]

    if not resolved_trades:
        return {"message": "No resolved trades yet — keep running the bot!"}

    # ── Win rate ──────────────────────────────────────────────
    wins   = [t for t in resolved_trades if _is_win(t)]
    losses = [t for t in resolved_trades if not _is_win(t)]
    win_rate = len(wins) / len(resolved_trades) if resolved_trades else 0

    # ── Profit factor ────────────────────────────────────────
    gross_profit = sum(t.get("pnl", 0) for t in wins   if t.get("pnl"))
    gross_loss   = sum(abs(t.get("pnl", 0)) for t in losses if t.get("pnl"))
    profit_factor = round(gross_profit / gross_loss, 3) if gross_loss > 0 else None

    # ── Sharpe ratio (simplified — using P&L as returns) ────
    pnls = [t.get("pnl", 0) for t in resolved_trades if t.get("pnl") is not None]
    sharpe = _sharpe(pnls) if len(pnls) >= 5 else None

    # ── Max drawdown ─────────────────────────────────────────
    max_dd = _max_drawdown(pnls) if pnls else None

    # ── Brier score (from calibration) ──────────────────────
    resolved_cal = [r for r in cal_records if r.get("brier_score") is not None]
    brier_scores = [r["brier_score"] for r in resolved_cal]
    avg_brier    = round(sum(brier_scores) / len(brier_scores), 4) if brier_scores else None

    return {
        "total_trades"  : len(resolved_trades),
        "wins"          : len(wins),
        "losses"        : len(losses),
        "win_rate"      : round(win_rate, 3),
        "profit_factor" : profit_factor,
        "sharpe_ratio"  : sharpe,
        "max_drawdown"  : max_dd,
        "brier_score"   : avg_brier,
        "gross_profit"  : round(gross_profit, 2),
        "gross_loss"    : round(gross_loss, 2),
    }


def _is_win(trade: Dict) -> bool:
    """A trade wins if the outcome matched the side."""
    outcome = trade.get("outcome")
    side    = trade.get("side", "")
    if outcome is None:
        return False
    return (side == "YES" and outcome == 1) or (side == "NO" and outcome == 0)


def _sharpe(pnls: List[float], risk_free: float = 0.0) -> Optional[float]:
    """Simplified Sharpe ratio: mean(pnl) / std(pnl)."""
    if len(pnls) < 2:
        return None
    mean = sum(pnls) / len(pnls)
    variance = sum((x - mean) ** 2 for x in pnls) / (len(pnls) - 1)
    std = math.sqrt(variance)
    if std == 0:
        return None
    return round((mean - risk_free) / std, 3)


def _max_drawdown(pnls: List[float]) -> float:
    """Largest peak-to-trough decline in cumulative P&L."""
    cumulative = []
    total = 0
    for p in pnls:
        total += p
        cumulative.append(total)

    peak    = cumulative[0]
    max_dd  = 0.0
    for val in cumulative:
        if val > peak:
            peak = val
        drawdown = (peak - val) / max(abs(peak), 1)
        if drawdown > max_dd:
            max_dd = drawdown

    return round(max_dd, 4)


# ─────────────────────────────────────────────
#  FAILURE LOG WRITER
# ─────────────────────────────────────────────

def update_failure_log(losses: List[Dict], cal_records: List[Dict]):
    """
    Append new loss entries to references/failure_log.md.
    The scanner and research agents read this before each run
    so the bot doesn't repeat past mistakes.
    """
    if not losses:
        print("[COMPOUND] No losses to log.")
        return

    # Build a lookup of calibration records by market_id
    cal_by_id = {r["market_id"]: r for r in cal_records}

    new_entries = []
    for trade in losses:
        market_id  = trade.get("market_id", "unknown")
        cal_record = cal_by_id.get(market_id)
        category   = classify_failure(trade, cal_record)

        outcome_str = "YES" if trade.get("outcome") == 1 else "NO"
        lesson      = _generate_lesson(trade, cal_record, category)
        date_str    = trade.get("timestamp", "")[:10]

        new_entries.append(
            f"| {date_str} "
            f"| {trade.get('question', '')[:40]} "
            f"| {trade.get('side','')} @ {round(trade.get('p_model',0)*100,1)}% "
            f"| {outcome_str} "
            f"| {trade.get('pnl', 'N/A')} "
            f"| {category} "
            f"| {lesson} |"
        )

    # Read existing log and append new rows
    with open(FAILURE_LOG_PATH, "r", encoding="utf-8") as f:
        existing = f.read()

    # Replace the placeholder row if still present
    existing = existing.replace(
        "| — | — | — | — | — | No trades yet | — |", ""
    ).rstrip()

    updated = existing + "\n" + "\n".join(new_entries) + "\n"

    with open(FAILURE_LOG_PATH, "w", encoding="utf-8") as f:
        f.write(updated)

    print(f"[COMPOUND] {len(new_entries)} loss(es) written to failure_log.md")


def _generate_lesson(trade: Dict, cal_record: Optional[Dict], category: str) -> str:
    """Generate a one-line lesson from a failed trade."""
    q       = trade.get("question", "")[:35]
    p_model = round(trade.get("p_model", 0.5) * 100, 1)
    edge    = round(abs(trade.get("edge", 0)) * 100, 1)

    lessons = {
        "bad_prediction" : f"Model said {p_model}% but was wrong — review sentiment sources for '{q[:20]}'",
        "bad_timing"     : f"Edge of {edge}% was too thin — wait for stronger signal next time",
        "external_shock" : f"High-confidence call reversed by unexpected event — check news freshness",
        "bad_execution"  : f"Risk check blocked a potential winner — review position sizing rules",
    }
    return lessons.get(category, "Review this trade manually")


# ─────────────────────────────────────────────
#  PERFORMANCE REPORT
# ─────────────────────────────────────────────

def print_performance_report(metrics: Dict):
    """Print a full performance dashboard to the terminal."""
    print(f"\n{'='*62}")
    print(f"  POLYBOT PERFORMANCE REPORT")
    print(f"  {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*62}")

    if "message" in metrics:
        print(f"\n  {metrics['message']}\n")
        return

    def fmt(val, suffix="", target=None, higher_better=True):
        if val is None:
            return "N/A"
        s = f"{val}{suffix}"
        if target is not None:
            ok = val >= target if higher_better else val <= target
            s += "  ✅" if ok else "  ❌"
        return s

    wr  = metrics.get("win_rate", 0) * 100
    pf  = metrics.get("profit_factor")
    sr  = metrics.get("sharpe_ratio")
    mdd = (metrics.get("max_drawdown") or 0) * 100
    bs  = metrics.get("brier_score")

    print(f"\n  ┌─ TRADING PERFORMANCE ──────────────────────────────┐")
    print(f"  │ Trades resolved : {metrics['total_trades']}  "
          f"({metrics['wins']} wins / {metrics['losses']} losses)")
    print(f"  │ Win Rate        : {fmt(round(wr,1), '%', target=60.0)}  (target: 60%+)")
    print(f"  │ Profit Factor   : {fmt(pf, '', target=1.5)}  (target: > 1.5)")
    print(f"  │ Sharpe Ratio    : {fmt(sr, '', target=2.0)}  (target: > 2.0)")
    print(f"  │ Max Drawdown    : {fmt(round(mdd,1), '%', target=8.0, higher_better=False)}  (block if > 8%)")
    print(f"  │ Gross Profit    : {metrics['gross_profit']}")
    print(f"  │ Gross Loss      : {metrics['gross_loss']}")
    print(f"  └────────────────────────────────────────────────────┘")

    print(f"\n  ┌─ MODEL CALIBRATION ────────────────────────────────┐")
    print(f"  │ Brier Score     : {fmt(bs, '', target=0.15, higher_better=False)}  (target: < 0.15)")
    print(f"  └────────────────────────────────────────────────────┘\n")


# ─────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────

def run_compound():
    print(f"\n{'='*62}")
    print(f"  POLYBOT — Step 5: Compound")
    print(f"  Time : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"{'='*62}\n")

    # ── 1. Load data ──────────────────────────────────────────
    trades      = load_trades()
    cal_records = _load_log()

    resolved_trades = [t for t in trades if t.get("outcome") is not None]
    losses          = [t for t in resolved_trades if not _is_win(t)]

    print(f"[COMPOUND] Trades loaded    : {len(trades)} total  "
          f"({len(resolved_trades)} resolved)")
    print(f"[COMPOUND] Calibration recs : {len(cal_records)}")

    # ── 2. Compute metrics ────────────────────────────────────
    metrics = compute_metrics(trades, cal_records)

    # ── 3. Log losses to failure_log.md ──────────────────────
    if losses:
        print(f"[COMPOUND] Processing {len(losses)} loss(es)...")
        update_failure_log(losses, cal_records)
    else:
        print("[COMPOUND] No losses to process — great work!")

    # ── 4. Print reports ──────────────────────────────────────
    print_performance_report(metrics)
    print_stats()

    print("[COMPOUND] Done. Lessons saved to references/failure_log.md\n")


if __name__ == "__main__":
    run_compound()
