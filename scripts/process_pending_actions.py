"""
=============================================================
  PolyBot — Deterministic pending-actions processor
=============================================================

Reads `state/pending_actions.jsonl` and executes each row using ONLY the
`sell_shares()` endpoint. Never calls `place_order`. Never buys the opposite
side as a "close". Refuses to act on markets that are not in
`active_positions.json`.

This script exists specifically because the 2026-04-19 12:34Z cloud run
hallucinated 5 "MANUAL_CLOSE" actions, interpreted them as `place_order(YES)`
buys, and re-opened 5 long-dated positions (M$275 total) that had already
been cleaned up. Same bug as 2026-04-18. Root cause: close logic was
Claude-authored inline Python in CLOUD_PROMPT.md. Fix: close logic is now
this script — deterministic, testable, and Claude cannot violate it.

Usage:
    python scripts/process_pending_actions.py

Supported action row shape (one per JSONL line):
    {"action": "close_position", "market_id": "...", "reason": "..."}

Any other action type is logged to stdout and skipped (not executed).
A close_position for a market not in `active_positions.json` is logged
and skipped — NEVER routed to any buy or sell call.

Exit codes:
    0 — ran to completion (processed/skipped counts printed).
    No non-zero exits: partial failures leave the file in place for retry.
=============================================================
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Dict, List

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from clients.factory import get_client
import position_registry
from scripts.log_paths import trades_path, ensure_current_month_dir
from scripts.notify import notify_closed

PENDING_PATH = "state/pending_actions.jsonl"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_actions(path: str) -> List[Dict]:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"  [SKIP] unparseable line: {line[:80]!r} ({e})")
    return out


def _append_trade_row(row: Dict) -> None:
    ensure_current_month_dir()
    with open(trades_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def _clear_pending(path: str) -> None:
    if os.path.exists(path):
        os.remove(path)


def _close_one(action: Dict, client) -> Dict:
    """Execute a single close_position action. Returns a summary dict.

    Hard rule: this function only calls `client.sell_shares()`. If the
    position isn't in the registry, we SKIP — we never buy the opposite side.
    """
    market_id = action.get("market_id")
    if not market_id:
        return {"status": "SKIP_MALFORMED", "action": action}

    positions = position_registry.load_active_positions()
    pos = positions.get(market_id)
    if pos is None:
        # The 2026-04-19 incident: Claude tried to "close" 5 markets that
        # weren't in the registry by buying the opposite side. Hard skip.
        return {
            "status": "SKIP_NOT_HELD",
            "market_id": market_id,
            "reason": action.get("reason", ""),
            "message": "market not in active_positions.json; refusing to act",
        }

    side = pos["side"]
    reason = action.get("reason", "manual_close")

    try:
        # THE ONLY ALLOWED CLOSE PATH. Never place_order, never buy opposite.
        sell_result = client.sell_shares(market_id, side)
    except Exception as e:
        return {
            "status": "SELL_FAILED",
            "market_id": market_id,
            "error": str(e),
        }

    # Registry cleanup + cooldown + exposure decrement (inside remove_position).
    removed = position_registry.remove_position(
        market_id, reason=f"manual_close: {reason}"
    )

    # Trade-log row. Uses `logged_at` (not `timestamp`) so the dashboard and
    # downstream tools treat it like every other status row.
    _append_trade_row({
        "status": "MANUAL_CLOSE",
        "market_id": market_id,
        "question": pos.get("question", ""),
        "side": side,
        "size": pos.get("size", 0),
        "reason": reason,
        "sell_result": sell_result,
        "logged_at": _utc_now(),
    })

    try:
        notify_closed(
            question=pos.get("question", ""),
            side=side,
            size=pos.get("size", 0),
            reason=reason,
        )
    except Exception as e:
        print(f"  [WARN] notify_closed failed: {e}")

    return {
        "status": "CLOSED",
        "market_id": market_id,
        "side": side,
        "size": pos.get("size", 0),
    }


def run() -> Dict:
    actions = _read_actions(PENDING_PATH)
    if not actions:
        print("No pending actions.")
        return {"processed": 0, "skipped": 0, "results": []}

    client = get_client()
    results = []
    processed = 0
    skipped = 0

    for action in actions:
        action_type = action.get("action", "")
        if action_type != "close_position":
            results.append({
                "status": "SKIP_UNKNOWN_ACTION",
                "action_type": action_type,
                "action": action,
            })
            skipped += 1
            print(f"  [SKIP] unknown action type: {action_type!r}")
            continue

        result = _close_one(action, client)
        results.append(result)
        status = result.get("status", "")
        if status == "CLOSED":
            processed += 1
            print(f"  [CLOSED] {result['market_id']} size=M${result.get('size',0)}")
        else:
            skipped += 1
            print(f"  [{status}] {result.get('market_id','?')}: "
                  f"{result.get('message') or result.get('error','')}")

    # Only clear the file if every action was handled (closed or explicitly
    # skipped for a reason that wouldn't change on retry — i.e. not SELL_FAILED).
    retryable = [r for r in results if r.get("status") == "SELL_FAILED"]
    if not retryable:
        _clear_pending(PENDING_PATH)
    else:
        # Keep only the retryable rows in the file.
        retry_mids = {r["market_id"] for r in retryable}
        remaining = [
            a for a in actions
            if a.get("action") == "close_position" and a.get("market_id") in retry_mids
        ]
        with open(PENDING_PATH, "w", encoding="utf-8") as f:
            for a in remaining:
                f.write(json.dumps(a) + "\n")

    summary = {"processed": processed, "skipped": skipped, "results": results}
    print(json.dumps(summary, indent=2, default=str))
    return summary


if __name__ == "__main__":
    run()
