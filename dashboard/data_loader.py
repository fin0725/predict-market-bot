"""Read-only adapters between bot files and dashboard view models."""
import json
import os
import re
from datetime import datetime, timezone
from typing import Dict, List

from scripts.log_paths import (
    predictions_path,
    trades_path,
    failure_log_path,
    current_month_dir,
)
from scripts.calibration import (
    compute_metrics,
    _iter_all_prediction_files,
    _read_jsonl as _read_jsonl_raw,
)
import position_registry
import bankroll
from dashboard import sync


def _iter_trade_files() -> List[str]:
    state_root = current_month_dir().split("/")[0]
    if not os.path.isdir(state_root):
        return []
    out = []
    for entry in sorted(os.listdir(state_root)):
        path = os.path.join(state_root, entry, "trades.jsonl")
        if os.path.exists(path):
            out.append(path)
    return out


def _read_jsonl(path: str) -> List[Dict]:
    return _read_jsonl_raw(path)


def _bot_status() -> str:
    if os.path.exists("STOP"):
        return "Stopped"
    return "Running"


def get_kpis() -> Dict:
    state = bankroll.load_state()
    metrics = compute_metrics()
    open_positions = position_registry.load_active_positions()
    return {
        "bankroll": state["bankroll"],
        "peak_bankroll": state["peak_bankroll"],
        "today_pnl": -state["daily_loss"],   # daily_loss is positive when losing
        "current_exposure": state.get("current_exposure", 0.0),
        "resolved_count": metrics["resolved_count"],
        "open_predictions": metrics["open_count"],
        "skipped_count": metrics["skipped_count"],
        "win_rate": metrics["win_rate"],
        "brier_score": metrics["brier_score"],
        "open_count": len(open_positions),
        "max_open": 15,
        "status": _bot_status(),
        "sync": sync.get_last_sync(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def get_open_positions() -> List[Dict]:
    positions = list(position_registry.load_active_positions().values())
    positions.sort(key=lambda p: p.get("entered_at", ""), reverse=True)
    return positions


def get_recent_activity(limit: int = 10) -> List[Dict]:
    events = []
    for path in _iter_all_prediction_files():
        for r in _read_jsonl(path):
            reasoning = r.get("reasoning") or {}
            p_model = r.get("p_model")
            edge = r.get("edge")
            p_str = f"p={int(p_model*100)}%" if p_model is not None else "p=?"
            edge_str = f"edge {edge*100:+.1f}%" if edge is not None else "edge ?"
            events.append({
                "type": "PRED",
                "ts": r.get("logged_at", ""),
                "market_id": r.get("market_id"),
                "question": r.get("question"),
                "summary": (
                    f"{p_str} ({edge_str}) -> "
                    f"{'SKIP' if r.get('skip_trade') else (r.get('side') or '?')}"
                ),
                "why": reasoning.get("final_reasoning") or r.get("skip_reason") or "",
            })
    for path in _iter_trade_files():
        for r in _read_jsonl(path):
            # Tag the row with the actual execute.py outcome (PLACED / SKIPPED
            # / BLOCKED) instead of a generic "TRADE" — the tag was previously
            # duplicated by the summary column, which made SKIPPED/BLOCKED
            # rows look like bets.
            status = (r.get("status") or "EXEC").upper()
            side = r.get("side") or ""
            size = r.get("size", 0) or 0
            if status == "PLACED":
                summary = f"{side} size {size}"
            elif status == "SKIPPED":
                summary = r.get("reason") or "skipped"
            elif status == "BLOCKED":
                summary = r.get("reason") or "blocked"
            else:
                summary = f"{status} {side} size {size}"
            events.append({
                "type": status,
                "ts": r.get("logged_at", ""),
                "market_id": r.get("market_id"),
                "question": r.get("question"),
                "summary": summary,
            })
    events.sort(key=lambda e: e["ts"], reverse=True)
    return events[:limit]


def get_closed_trades() -> List[Dict]:
    """Return resolved predictions that were backed by an actual PLACED trade.

    Previously this returned every resolved prediction record, which made the
    dashboard overcount: SKIPPED and BLOCKED predictions showed up as "Closed
    Trades" even though no position was ever opened, and the same market could
    appear multiple times (once per run Claude predicted on it) because
    record_resolution() back-fills outcome on every past prediction matching
    the market_id.

    Filter: outcome is set AND skip_trade is false AND the market_id appears
    in trades.jsonl with status=PLACED somewhere in history.
    """
    placed_mids = set()
    for path in _iter_trade_files():
        for r in _read_jsonl(path):
            if r.get("status") == "PLACED":
                placed_mids.add(r["market_id"])

    out = []
    for path in _iter_all_prediction_files():
        for r in _read_jsonl(path):
            if (
                r.get("outcome") is not None
                and not r.get("skip_trade")
                and r.get("market_id") in placed_mids
            ):
                out.append(r)
    out.sort(key=lambda r: r.get("resolved_at", ""), reverse=True)
    return out


def get_all_predictions() -> List[Dict]:
    out = []
    for path in _iter_all_prediction_files():
        out.extend(_read_jsonl(path))
    out.sort(key=lambda r: r.get("logged_at", ""), reverse=True)
    return out


_FAILURE_ROW_RE = re.compile(
    r"^\|\s*(?P<date>\d{4}-\d{2}-\d{2})\s*\|"
    r"\s*(?P<question>[^|]+)\|"
    r"\s*(?P<predicted>[\d.]+)\s*\|"
    r"\s*(?P<outcome>\d+)\s*\|"
    r"\s*(?P<loss>-?[\d.]+)\s*\|"
    r"\s*(?P<category>[a-z_]+)\s*\|"
    r"\s*(?P<lesson>[^|]+)\|\s*$"
)


def get_failure_summary() -> Dict:
    path = failure_log_path()
    if not os.path.exists(path):
        return {"total": 0, "by_category": {}, "recent": []}
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            m = _FAILURE_ROW_RE.match(line.strip())
            if not m:
                continue
            rows.append({
                "date": m.group("date"),
                "question": m.group("question").strip(),
                "predicted": float(m.group("predicted")),
                "outcome": int(m.group("outcome")),
                "loss": float(m.group("loss")),
                "category": m.group("category"),
                "lesson": m.group("lesson").strip(),
            })
    by_cat = {}
    for r in rows:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    rows.sort(key=lambda r: r["date"], reverse=True)
    return {"total": len(rows), "by_category": by_cat, "recent": rows[:20]}
