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
