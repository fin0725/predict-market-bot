"""Reconcile Manifold share holdings against local active_positions.json.

Sums the user's *filled* bets per (market, outcome), subtracts anything the
local registry is actively tracking, and reports the orphan share holdings
that the bot is blind to. `--execute` sells those orphans via the new
`sell_shares` path; default is dry-run so nothing hits production without
explicit confirmation.

Why this exists: the pre-`sell_shares` close path ("buy opposite side, rely
on AMM auto-redemption") leaks residual shares whenever entry and close
prices differ. A concurrent double-close on 2026-04-18 made it worse by
doubling every orphan. This script cleans that up and doubles as the first
live test of the new sell flow.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Tuple

# Work whether invoked from repo root (`python scripts/cleanup_...py`) or
# from inside scripts/ (`python cleanup_...py`).
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
os.chdir(_REPO_ROOT)  # so .env and state/ resolve against the repo root


def _load_dotenv(path: str = ".env") -> None:
    """Stdlib-only .env loader so local runs pick up MANIFOLD_API_KEY without
    requiring python-dotenv. Cloud routines get the key from the Cloud
    Environment and don't read this file."""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()

from clients.factory import get_client  # noqa: E402 — must come after dotenv
import position_registry  # noqa: E402
import bankroll  # noqa: E402
from scripts.log_paths import trades_path, ensure_current_month_dir  # noqa: E402


def _append_cleanup_trade(row: Dict) -> None:
    """Append a CLEANUP_SELL row to the current month's trades.jsonl so the
    dashboard and calibration see the action. Keeps dashboard always in sync."""
    ensure_current_month_dir()
    with open(trades_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def _reconcile_bankroll(client) -> Dict:
    """After any Manifold mutation, refetch real cash balance and rewrite
    bankroll.json so the dashboard's local view matches reality. Net worth
    = cash + sum(active_position sizes at entry price). The next routine
    run's resolve step will roll each position's P/L in when it settles."""
    cash = client.get_balance()
    active = position_registry.load_active_positions()
    exposure = sum(float(p.get("size", 0)) for p in active.values())
    net_worth = round(cash + exposure, 2)

    state = bankroll.load_state()
    state["bankroll"] = net_worth
    state["current_exposure"] = round(exposure, 2)
    if net_worth > state.get("peak_bankroll", 0):
        state["peak_bankroll"] = net_worth
    bankroll.save_state(state)
    return {"cash": cash, "exposure": exposure, "net_worth": net_worth}


def aggregate_net_shares(bets: List[Dict]) -> Dict[Tuple[str, str], float]:
    """Reduce a stream of filled bets to net (market_id, outcome) → shares.

    A BUY adds shares of its outcome; a SELL (amount<0 or shares<0 on the
    same outcome) removes them. Manifold returns `shares` as a signed number
    on sells, so summing naively gives the correct net holding.
    """
    totals: Dict[Tuple[str, str], float] = defaultdict(float)
    for b in bets:
        mid = b.get("contractId")
        outcome = b.get("outcome")
        shares = b.get("shares")
        if not mid or outcome not in ("YES", "NO") or shares is None:
            continue
        totals[(mid, outcome)] += float(shares)
    return {k: v for k, v in totals.items() if abs(v) > 1e-6}


def classify(
    net_shares: Dict[Tuple[str, str], float],
    active: Dict[str, Dict],
) -> Tuple[List[Dict], List[Dict]]:
    """Split net holdings into 'tracked' (matches active_positions) and 'orphan'."""
    tracked, orphan = [], []
    for (mid, outcome), shares in net_shares.items():
        if shares <= 0:
            continue
        pos = active.get(mid)
        if pos and pos.get("side") == outcome:
            tracked.append({
                "market_id": mid, "side": outcome, "shares": shares,
                "question": pos.get("question", mid),
            })
        else:
            orphan.append({
                "market_id": mid, "side": outcome, "shares": shares,
                "question": mid,  # we don't know the question for orphans
            })
    return tracked, orphan


def _print_table(rows: List[Dict], title: str) -> None:
    print(f"\n=== {title} ({len(rows)}) ===")
    if not rows:
        print("  (none)")
        return
    for r in rows:
        q = (r.get("question") or r["market_id"])[:60]
        print(f"  {r['side']:>3}  {r['shares']:>10.2f}  {r['market_id']}  {q}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--execute", action="store_true",
                    help="Actually sell orphan holdings. Default is dry-run.")
    ap.add_argument("--sync-only", action="store_true",
                    help="Skip selling, only reconcile bankroll.json against "
                         "live Manifold balance. Useful after any manual "
                         "action that took the dashboard out of sync.")
    args = ap.parse_args()

    client = get_client()

    if args.sync_only:
        summary = _reconcile_bankroll(client)
        print(f"Reconciled bankroll: cash=M${summary['cash']:.2f}  "
              f"exposure=M${summary['exposure']:.2f}  "
              f"net_worth=M${summary['net_worth']:.2f}")
        return 0

    print("Fetching filled bets from Manifold...")
    bets = client.get_filled_bets()
    print(f"  {len(bets)} filled bets total")

    net = aggregate_net_shares(bets)
    active = position_registry.load_active_positions()
    tracked, orphan = classify(net, active)

    _print_table(tracked, "TRACKED (in active_positions.json, leave alone)")
    _print_table(orphan, "ORPHAN (phantom residuals — candidates to sell)")

    if not orphan:
        print("\nNo orphan residuals. Nothing to clean up.")
        return 0

    if not args.execute:
        print("\nDry-run mode. Re-run with --execute to actually sell these holdings.")
        return 0

    print("\n--execute set. Selling orphan holdings...")
    successes, failures = 0, 0
    for row in orphan:
        mid, side = row["market_id"], row["side"]
        try:
            resp = client.sell_shares(mid, side)
            proceeds = -float(resp.get("amount", 0))
            shares_sold = -float(resp.get("shares", 0))
            print(f"  SOLD  {side} {row['shares']:.2f} on {mid}  "
                  f"-> +M${proceeds:.2f}  ({shares_sold:.2f} shares)")
            _append_cleanup_trade({
                "status": "CLEANUP_SELL",
                "market_id": mid,
                "question": row.get("question", mid),
                "side": side,
                "shares_sold": shares_sold,
                "proceeds": round(proceeds, 2),
                "prob_after": resp.get("probAfter"),
                "order_id": resp.get("betId"),
                "reason": "phantom_residual_cleanup",
                "logged_at": datetime.now(timezone.utc).isoformat(),
            })
            successes += 1
        except Exception as e:
            print(f"  FAIL  {side} {row['shares']:.2f} on {mid}  -> {e}")
            failures += 1
    print(f"\nDone. {successes} sold, {failures} failed.")

    summary = _reconcile_bankroll(client)
    print(f"Reconciled bankroll: cash=M${summary['cash']:.2f}  "
          f"exposure=M${summary['exposure']:.2f}  "
          f"net_worth=M${summary['net_worth']:.2f}")

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
