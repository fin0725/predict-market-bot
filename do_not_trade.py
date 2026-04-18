"""
Persistent list of markets that should not be traded until a specific date.

Used to remember *structural* skip decisions — e.g. "this fight was
postponed past the market close so the market will resolve N/A" — so that
a future cloud run doesn't re-research the same market and place a bet
anyway. Epistemic skips ("only 5 sources", "edge too small") do NOT go
here: those can legitimately flip next cycle when news breaks or the
market price moves.

Entries auto-expire by their `until` date. Past that point the market
becomes tradeable again (useful when a postponed fight gets rescheduled,
or when an ambiguous question is clarified).

Structural keywords for the execute.py backstop (case-insensitive):
  - postpone / postponed
  - cancel / cancelled / cancellation
  - n/a / not applicable / resolves n/a
  - unresolvable
  - ambiguous
  - resolves mkt
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Dict, Optional

DO_NOT_TRADE_PATH = "state/do_not_trade.json"

# Regex matching skip reasons that indicate a *structural* (not epistemic)
# problem. Kept loose on purpose — the goal is to catch natural-language
# phrases the cloud Claude is likely to emit.
STRUCTURAL_PATTERNS = [
    r"\bpostpone",          # postpone, postponed
    r"\bcancel",            # cancel, cancelled, cancellation
    r"\bn/a\b",
    r"not\s+applicable",
    r"unresolvable",
    r"ambiguous",
    r"resolves?\s+mkt",
    r"resolves?\s+cancel",
]
_STRUCTURAL_RE = re.compile("|".join(STRUCTURAL_PATTERNS), re.IGNORECASE)


def _ensure_state_dir() -> None:
    os.makedirs(os.path.dirname(DO_NOT_TRADE_PATH), exist_ok=True)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _load_raw() -> Dict[str, Dict]:
    if not os.path.exists(DO_NOT_TRADE_PATH):
        return {}
    try:
        with open(DO_NOT_TRADE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save(entries: Dict[str, Dict]) -> None:
    _ensure_state_dir()
    tmp = DO_NOT_TRADE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f, indent=2, default=str)
    os.replace(tmp, DO_NOT_TRADE_PATH)


def _parse_until(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _prune_expired(entries: Dict[str, Dict]) -> Dict[str, Dict]:
    """Drop entries whose `until` is in the past. Mutates nothing outside its return."""
    now = _now()
    fresh = {}
    for mid, entry in entries.items():
        until = _parse_until(entry.get("until", ""))
        if until is None or until > now:
            fresh[mid] = entry
    return fresh


def load() -> Dict[str, Dict]:
    """Return current live entries (expired ones auto-dropped)."""
    raw = _load_raw()
    fresh = _prune_expired(raw)
    if len(fresh) != len(raw):
        _save(fresh)
    return fresh


def is_blocked(market_id: str) -> bool:
    """True iff the market is currently on the do-not-trade list."""
    return market_id in load()


def add(
    market_id: str,
    reason: str,
    until: str,
    added_by: str = "",
    skip_type: str = "structural",
) -> None:
    """Add or overwrite an entry. `until` must be ISO 8601 UTC."""
    entries = load()
    entries[market_id] = {
        "reason": reason,
        "skip_type": skip_type,
        "until": until,
        "added_by": added_by or f"manual_{_now().isoformat()}",
        "added_at": _now().isoformat(),
    }
    _save(entries)


def remove(market_id: str) -> bool:
    """Remove a specific entry (e.g. operator override). Returns True if removed."""
    entries = load()
    if market_id not in entries:
        return False
    del entries[market_id]
    _save(entries)
    return True


def is_structural_reason(reason: str) -> bool:
    """Heuristic: does this skip reason describe a market-mechanism problem
    rather than a knowledge gap we could close with more research?"""
    if not reason:
        return False
    return bool(_STRUCTURAL_RE.search(reason))
