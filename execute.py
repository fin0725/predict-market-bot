"""
=============================================================
  PolyBot v2 — Execution
=============================================================
  Takes a single prediction (Claude's output) and:
    1. Checks STOP kill switch
    2. Checks if market already held -> BLOCK
    3. Checks slippage between predicted p_market and live price -> BLOCK if > 2pp
    4. Builds a TradeProposal and runs validate_risk.check_trade
    5. If approved, places limit order via the active client
    6. On success: records trade row + adds to position_registry + updates exposure
=============================================================
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from typing import Dict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))

from clients.factory import get_client
from validate_risk import TradeProposal, check_trade, print_risk_report
import position_registry
import bankroll
import do_not_trade
from scripts.calibration import log_prediction
from scripts.log_paths import trades_path, ensure_current_month_dir
from scripts.notify import notify_placed

SLIPPAGE_LIMIT = 0.02   # 2 percentage points
MAX_DAYS_TO_RESOLUTION = 10   # short horizon: fast resolution → fast feedback, fast exposure turnover. Kept in sync with scanner.CONFIG['max_days_to_close'] (bumped 7→10 on 2026-05-05).


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_trade(row: Dict) -> None:
    ensure_current_month_dir()
    with open(trades_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def execute_prediction(prediction: Dict, expires_at: str = "") -> Dict:
    """
    Execute a single prediction. Returns a status dict:
      {"status": "PLACED" | "BLOCKED" | "SKIPPED", ...}
    """
    market_id = prediction["market_id"]
    question = prediction["question"]
    p_model = prediction["p_model"]
    p_market_at_pred = prediction["p_market"]
    side = prediction["side"]

    # Deterministic prediction log. Previously Claude called log_prediction()
    # itself per CLOUD_PROMPT.md, but the 2026-04-20 00:26Z run placed M$55 on
    # l5ttgczEut without writing a prediction row, leaving calibration blind.
    # log_prediction is idempotent (dedups on open market_id) so this is safe
    # even if older code paths or prompts still call it upstream.
    # Attach close_time so downstream readers (dashboard, calibration) can
    # show each prediction's ending date without re-hitting the platform API.
    # Best-effort: log_prediction dedups on open market_id, so it's fine if
    # the lookup fails or the row was already written.
    if not prediction.get("close_time"):
        try:
            close_dt = get_client().get_market_close_time(market_id)
            if close_dt:
                prediction["close_time"] = close_dt.isoformat()
        except Exception:
            pass

    try:
        log_prediction(prediction)
    except Exception:
        pass

    # 0. Kill switch
    if os.path.exists("STOP"):
        return _blocked(market_id, question, "STOP_FILE_EXISTS")

    # 1. Skip flag
    if prediction.get("skip_trade"):
        skip_reason = prediction.get("skip_reason", "skip_trade=true")
        row = {
            "market_id": market_id, "question": question, "status": "SKIPPED",
            "reason": skip_reason, "logged_at": _utc_now(),
        }
        _record_trade(row)

        # Backstop: if the skip reason sounds structural (postponed, cancelled,
        # N/A, ambiguous, resolves MKT), add to do_not_trade so the next run
        # doesn't re-research and place a bet. Uses market close_time as the
        # expiry; falls back to 30 days if close_time isn't fetchable. Claude
        # is also instructed to call this explicitly, this is belt-and-suspenders.
        if do_not_trade.is_structural_reason(skip_reason):
            until_iso = ""
            try:
                close_dt = get_client().get_market_close_time(market_id)
                if close_dt:
                    until_iso = close_dt.isoformat()
            except Exception:
                pass
            if not until_iso:
                until_iso = (
                    datetime.now(timezone.utc) + timedelta(days=30)
                ).isoformat()
            do_not_trade.add(
                market_id, reason=skip_reason, until=until_iso,
                added_by="execute_py_backstop",
            )
        return row

    # 2. Already held
    if position_registry.is_held(market_id):
        return _blocked(market_id, question, "ALREADY_HELD")

    # 2b. Cooldown gate (24h after a position closes)
    if position_registry.cooldown_active(market_id):
        return _blocked(market_id, question, "COOLDOWN_ACTIVE")

    # 3. Slippage check
    client = get_client()
    try:
        live_price = client.get_market_price(market_id)
    except Exception as e:
        return _blocked(market_id, question, f"PRICE_FETCH_FAILED: {e}")
    if abs(live_price - p_market_at_pred) > SLIPPAGE_LIMIT:
        return _blocked(market_id, question,
                        f"SLIPPAGE: live {live_price:.3f} vs prediction {p_market_at_pred:.3f}")

    # 3b. Time-to-resolution gate — refuse to lock capital in long-dated markets.
    try:
        close_dt = client.get_market_close_time(market_id)
    except Exception as e:
        return _blocked(market_id, question, f"CLOSE_TIME_FETCH_FAILED: {e}")
    if close_dt is None:
        return _blocked(market_id, question, "NO_CLOSE_TIME")
    days_to_close = (close_dt - datetime.now(timezone.utc)).total_seconds() / 86400
    if days_to_close > MAX_DAYS_TO_RESOLUTION:
        return _blocked(
            market_id, question,
            f"CLOSE_TOO_FAR: {days_to_close:.1f}d > {MAX_DAYS_TO_RESOLUTION}d cap",
            days_to_close=round(days_to_close, 1),
        )

    # 4. Risk check
    state = bankroll.reset_daily_loss_if_new_day(bankroll.load_state())
    open_count = len(position_registry.load_active_positions())
    proposal = TradeProposal(
        market_id=market_id,
        question=question,
        p_model=p_model,
        p_market=live_price,
        side=side,
        bankroll=state["bankroll"],
        open_positions=open_count,
        daily_loss=state["daily_loss"],
        current_exposure=state["current_exposure"],
        peak_bankroll=state["peak_bankroll"],
    )
    risk = check_trade(proposal)
    print_risk_report(proposal, risk)
    if not risk.passed:
        return _blocked(market_id, question, "RISK_CHECK_FAILED",
                        failures=risk.failures, warnings=risk.warnings)

    # 5. Place market order
    try:
        order = client.place_order(market_id, side, risk.position_size)
    except Exception as e:
        return _blocked(market_id, question, f"PLACE_ORDER_FAILED: {e}")

    # 6. Verify the order actually filled before counting it as a position.
    # Manifold market orders normally fill immediately; if the response is
    # non-filled we treat it as a blocked trade (no exposure recorded, no
    # ghost position in the registry).
    filled_amount = float(order.get("amount") or 0.0)
    if not order.get("isFilled", True) or filled_amount <= 0:
        return _blocked(
            market_id, question, "ORDER_NOT_FILLED",
            order=order,
        )

    # 7. Record success — use actual filled amount, not requested size.
    state["current_exposure"] += filled_amount
    bankroll.save_state(state)
    position_registry.add_position(
        market_id=market_id, question=question, side=side,
        entry_price=live_price, size=filled_amount,
        p_model_at_entry=p_model, expires_at=expires_at,
    )
    row = {
        "status": "PLACED",
        "market_id": market_id, "question": question,
        "side": side, "size": filled_amount, "requested_size": risk.position_size,
        "entry_price": live_price, "p_model_at_entry": p_model,
        "edge_at_entry": risk.edge, "ev_at_entry": risk.expected_value,
        "order_id": order.get("id") or order.get("betId"),
        "logged_at": _utc_now(),
    }
    _record_trade(row)
    notify_placed(
        question=question, side=side, entry_price=live_price,
        size=filled_amount, edge=risk.edge,
        order_id=row["order_id"] or "",
    )
    return row


def _blocked(market_id: str, question: str, reason: str, **extra) -> Dict:
    row = {
        "status": "BLOCKED",
        "market_id": market_id, "question": question,
        "reason": reason, "logged_at": _utc_now(),
    }
    row.update(extra)
    _record_trade(row)
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description="Execute one or more predictions.")
    parser.add_argument("--prediction-file", required=True,
                        help="Path to a JSON file containing a list of prediction dicts.")
    args = parser.parse_args()
    with open(args.prediction_file, "r", encoding="utf-8") as f:
        preds = json.load(f)
    for p in preds:
        result = execute_prediction(p)
        print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
