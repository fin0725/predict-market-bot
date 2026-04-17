"""Write-side actions invoked from the dashboard UI."""
import json
import os
from datetime import datetime, timezone

STOP_PATH = "STOP"
TRIGGER_NOW_PATH = "TRIGGER_NOW"
PENDING_ACTIONS_PATH = "state/pending_actions.jsonl"
SCAN_RATELIMIT_SECONDS = 600   # 10 minutes


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def stop_bot() -> None:
    with open(STOP_PATH, "w", encoding="utf-8") as f:
        f.write(_utc_now())


def resume_bot() -> None:
    if os.path.exists(STOP_PATH):
        os.remove(STOP_PATH)


def is_scan_rate_limited() -> bool:
    if not os.path.exists(TRIGGER_NOW_PATH):
        return False
    # Prefer the timestamp recorded inside the file (testable under freeze_time);
    # fall back to filesystem mtime if the file is empty or unparseable.
    try:
        with open(TRIGGER_NOW_PATH, "r", encoding="utf-8") as f:
            ts_text = f.read().strip()
        last_ts = datetime.fromisoformat(ts_text).timestamp()
    except (OSError, ValueError):
        last_ts = os.path.getmtime(TRIGGER_NOW_PATH)
    age = datetime.now(timezone.utc).timestamp() - last_ts
    return age < SCAN_RATELIMIT_SECONDS


def request_force_scan() -> None:
    with open(TRIGGER_NOW_PATH, "w", encoding="utf-8") as f:
        f.write(_utc_now())


def enqueue_close_position(market_id: str, reason: str) -> None:
    os.makedirs(os.path.dirname(PENDING_ACTIONS_PATH), exist_ok=True)
    row = {
        "action": "close_position",
        "market_id": market_id,
        "reason": reason,
        "requested_at": _utc_now(),
    }
    with open(PENDING_ACTIONS_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
