"""
Active position tracking + duplicate prevention.

Used by:
  - scanner.py to filter already-held markets out of candidate lists
  - validate_risk.py callsite (execute.py) to block duplicate trades
  - resolve.py to remove resolved positions and start cooldown
  - dashboard data_loader to display open positions
"""
import json
import os
from datetime import datetime, timezone, timedelta
from typing import Dict, Optional

REGISTRY_PATH = "state/active_positions.json"
COOLDOWN_LOG_PATH = "state/position_cooldowns.json"
COOLDOWN_HOURS = 24


def _ensure_logs_dir() -> None:
    os.makedirs(os.path.dirname(REGISTRY_PATH), exist_ok=True)


def _read_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _atomic_write_json(path: str, data) -> None:
    _ensure_logs_dir()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
    os.replace(tmp, path)


def load_active_positions() -> Dict[str, Dict]:
    return _read_json(REGISTRY_PATH, {})


def _load_cooldowns() -> Dict[str, str]:
    return _read_json(COOLDOWN_LOG_PATH, {})


def add_position(
    market_id: str,
    question: str,
    side: str,
    entry_price: float,
    size: float,
    p_model_at_entry: float,
    expires_at: str,
) -> None:
    positions = load_active_positions()
    positions[market_id] = {
        "market_id": market_id,
        "question": question,
        "side": side,
        "entry_price": entry_price,
        "size": size,
        "p_model_at_entry": p_model_at_entry,
        "entered_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": expires_at,
    }
    _atomic_write_json(REGISTRY_PATH, positions)


def remove_position(market_id: str, reason: str) -> Optional[Dict]:
    """Remove an active position, start its cooldown, and decrement bankroll
    exposure by the position's entry size.

    Callers (resolve.py, manual-close flow) must NOT decrement exposure
    separately — this function is the single source of truth. Before
    2026-04-18 the manual-close path skipped the decrement, leaving
    exposure stuck at stale values that blocked legitimate trades.
    """
    positions = load_active_positions()
    removed = positions.pop(market_id, None)
    if removed is None:
        return None
    _atomic_write_json(REGISTRY_PATH, positions)

    # Decrement bankroll exposure by the position's size. Imported lazily
    # to avoid a circular import (bankroll doesn't depend on registry, but
    # keeping the import here makes the dependency direction explicit).
    try:
        import bankroll
        size = float(removed.get("size", 0.0) or 0.0)
        if size > 0:
            state = bankroll.load_state()
            state["current_exposure"] = max(
                0.0, float(state.get("current_exposure", 0.0)) - size,
            )
            bankroll.save_state(state)
    except Exception as e:
        # Never let a bankroll write failure block the position removal.
        print(f"[WARN] remove_position: failed to decrement exposure: {e}")

    # Record cooldown
    cooldowns = _load_cooldowns()
    cooldowns[market_id] = datetime.now(timezone.utc).isoformat()
    _atomic_write_json(COOLDOWN_LOG_PATH, cooldowns)

    removed["closed_reason"] = reason
    removed["closed_at"] = cooldowns[market_id]
    return removed


def is_held(market_id: str) -> bool:
    return market_id in load_active_positions()


def cooldown_active(market_id: str) -> bool:
    cooldowns = _load_cooldowns()
    ts = cooldowns.get(market_id)
    if not ts:
        return False
    closed_at = datetime.fromisoformat(ts)
    if closed_at.tzinfo is None:
        closed_at = closed_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) < closed_at + timedelta(hours=COOLDOWN_HOURS)
