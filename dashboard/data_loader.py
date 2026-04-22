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
            elif status == "CLEANUP_SELL":
                proceeds = r.get("proceeds") or 0
                shares_sold = r.get("shares_sold") or 0
                summary = (
                    f"sold {side} {shares_sold:.2f} shares -> +M${proceeds:.2f} "
                    f"({r.get('reason') or 'phantom_cleanup'})"
                )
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


def _load_trades_by_market() -> Dict[str, List[Dict]]:
    """Index trades.jsonl rows by market_id, sorted by logged_at ascending."""
    by_mid: Dict[str, List[Dict]] = {}
    for path in _iter_trade_files():
        for row in _read_jsonl(path):
            mid = row.get("market_id")
            if not mid:
                continue
            by_mid.setdefault(mid, []).append(row)
    for mid in by_mid:
        by_mid[mid].sort(key=lambda r: r.get("logged_at", ""))
    return by_mid


def _exec_status_for(pred: Dict, trades: List[Dict]) -> Dict:
    """Join a prediction to its trade attempts. Returns a dict with
    `exec_status` (PLACED/BLOCKED/SKIPPED/None) and `exec_reason` (the
    trade row's reason string, if any).

    A single prediction can map to multiple trade rows when execute.py
    retries (BLOCKED → PLACED). PLACED wins; otherwise the latest status
    is returned so users see the terminal outcome.
    """
    pred_ts = pred.get("logged_at", "")
    # Only consider trades at-or-after the prediction and within a wide
    # window (two cloud-routine cycles = 12h) so a retry on the following
    # run still resolves correctly but unrelated re-predictions next week
    # don't bleed through.
    candidates = [t for t in trades if t.get("logged_at", "") >= pred_ts]
    if not candidates:
        return {"exec_status": None, "exec_reason": None}
    for t in candidates:
        if t.get("status") == "PLACED":
            return {"exec_status": "PLACED", "exec_reason": t.get("reason") or None}
    last = candidates[-1]
    return {"exec_status": last.get("status"), "exec_reason": last.get("reason") or None}


def get_all_predictions() -> List[Dict]:
    trades_by_mid = _load_trades_by_market()
    out = []
    for path in _iter_all_prediction_files():
        for row in _read_jsonl(path):
            enriched = dict(row)
            enriched.update(_exec_status_for(row, trades_by_mid.get(row.get("market_id", ""), [])))
            out.append(enriched)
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
