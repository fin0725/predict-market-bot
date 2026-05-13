"""
Bankroll state — small JSON file tracking total funds, daily loss, and peak.

Replaces the v1 logs/portfolio.json. Active positions live in position_registry;
trade history lives in trades.jsonl. This file ONLY tracks aggregate bankroll state.
"""
import json
import os
from datetime import datetime, timezone
from typing import Dict

BANKROLL_PATH = "state/bankroll.json"

DEFAULT_STATE = {
    "bankroll": 10_000.0,
    "peak_bankroll": 10_000.0,
    "daily_loss": 0.0,
    "last_reset_date": "",
    "current_exposure": 0.0,
}


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def load_state() -> Dict:
    if not os.path.exists(BANKROLL_PATH):
        return dict(DEFAULT_STATE)
    with open(BANKROLL_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state: Dict) -> None:
    os.makedirs(os.path.dirname(BANKROLL_PATH), exist_ok=True)
    tmp = BANKROLL_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, BANKROLL_PATH)


def reset_daily_loss_if_new_day(state: Dict) -> Dict:
    today = _today()
    if state.get("last_reset_date") != today:
        state["daily_loss"] = 0.0
        state["last_reset_date"] = today
        save_state(state)
    return state


def record_loss(state: Dict, amount: float) -> Dict:
    state["bankroll"] -= amount
    state["daily_loss"] += amount
    save_state(state)
    return state


def record_win(state: Dict, profit: float) -> Dict:
    state["bankroll"] += profit
    if state["bankroll"] > state["peak_bankroll"]:
        state["peak_bankroll"] = state["bankroll"]
    save_state(state)
    return state


def sync_bankroll_from_manifold(client) -> Dict:
    """Reconcile local bankroll cash against Manifold's reported balance.

    Drift can accumulate when resolve.py misses a settlement (Manifold redeemed
    a position but local state didn't pick it up). This was the cause of the
    2026-04-29 → 2026-05-13 drawdown-gate freeze: local cash showed M$996 while
    Manifold held M$1159, falsely tripping the 8% drawdown cap and blocking
    every trade for 14 days.

    Updates only the `bankroll` (cash) field. `peak_bankroll` is bumped if
    the new balance exceeds it; never lowered (peak is monotonic for drawdown).
    `current_exposure` is left alone — it's maintained by execute.py + remove_position.

    On any API failure or implausible balance (<= 0), state is untouched and
    the caller receives an error string in the returned dict.
    """
    prev = load_state()
    prev_cash = prev.get("bankroll", 0.0)
    prev_peak = prev.get("peak_bankroll", prev_cash)

    try:
        balance = float(client.get_balance())
    except Exception as exc:  # network, auth, schema — all treated equally
        return {
            "synced": False,
            "error": f"get_balance failed: {exc}",
            "previous_bankroll": prev_cash,
        }

    if balance <= 0.0:
        return {
            "synced": False,
            "error": f"get_balance returned implausible value: {balance}",
            "previous_bankroll": prev_cash,
        }

    state = dict(prev)
    state["bankroll"] = balance
    peak_bumped = balance > prev_peak
    if peak_bumped:
        state["peak_bankroll"] = balance
    save_state(state)

    return {
        "synced": True,
        "previous_bankroll": prev_cash,
        "new_bankroll": balance,
        "delta": round(balance - prev_cash, 4),
        "peak_bumped": peak_bumped,
        "new_peak": state["peak_bankroll"],
    }
