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
    positions = load_active_positions()
    removed = positions.pop(market_id, None)
    if removed is None:
        return None
    _atomic_write_json(REGISTRY_PATH, positions)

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
