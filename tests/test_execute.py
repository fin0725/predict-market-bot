"""Tests for execute.py against the v2 prediction schema and platform interface."""
import json
import os
from datetime import datetime, timezone, timedelta
from unittest.mock import MagicMock

import pytest

import execute
import position_registry
from scripts.log_paths import trades_path


@pytest.fixture
def fake_client(monkeypatch):
    client = MagicMock()
    client.get_market_price.return_value = 0.49
    # Default: market closes in 2 days (under the 7-day cap).
    client.get_market_close_time.return_value = (
        datetime.now(timezone.utc) + timedelta(days=2)
    )
    # Manifold's market-order response shape: isFilled=True + filled amount
    client.place_order.return_value = {
        "id": "bet_xyz", "betId": "bet_xyz",
        "isFilled": True, "amount": 50.0, "shares": 100.0,
    }
    monkeypatch.setattr("execute.get_client", lambda: client)
    return client


def test_skips_when_skip_trade_true(fake_client, tmp_logs, sample_prediction):
    sample_prediction["skip_trade"] = True
    sample_prediction["skip_reason"] = "LOW_CONFIDENCE"
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "SKIPPED"
    fake_client.place_order.assert_not_called()


def test_structural_skip_auto_adds_to_do_not_trade(fake_client, tmp_logs, sample_prediction):
    """Epistemic skips stay in trades.jsonl only; structural skips also land
    in state/do_not_trade.json so the next run won't re-research."""
    import do_not_trade

    sample_prediction["skip_trade"] = True
    sample_prediction["skip_reason"] = "Fight postponed past market close; resolves N/A"
    result = execute.execute_prediction(sample_prediction)

    assert result["status"] == "SKIPPED"
    assert do_not_trade.is_blocked(sample_prediction["market_id"]) is True
    entry = do_not_trade.load()[sample_prediction["market_id"]]
    assert "postponed" in entry["reason"].lower()
    assert entry["added_by"] == "execute_py_backstop"


def test_epistemic_skip_does_not_add_to_do_not_trade(fake_client, tmp_logs, sample_prediction):
    import do_not_trade

    sample_prediction["skip_trade"] = True
    sample_prediction["skip_reason"] = "Fewer than 8 sources gathered; edge too small (2.6%)"
    execute.execute_prediction(sample_prediction)

    assert do_not_trade.is_blocked(sample_prediction["market_id"]) is False


def test_skips_when_already_held(fake_client, tmp_logs, sample_prediction):
    position_registry.add_position(
        market_id=sample_prediction["market_id"], question="Q?",
        side="YES", entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "ALREADY_HELD" in result["reason"]
    fake_client.place_order.assert_not_called()


def test_aborts_on_slippage(fake_client, tmp_logs, sample_prediction):
    fake_client.get_market_price.return_value = 0.55  # moved 6 pp from 0.49 in prediction
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "SLIPPAGE" in result["reason"]


def test_blocks_when_stop_file_exists(fake_client, tmp_logs, sample_prediction, monkeypatch):
    monkeypatch.chdir(tmp_logs.parent)
    open("STOP", "w").close()
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "STOP" in result["reason"]
    fake_client.place_order.assert_not_called()


def test_places_trade_and_records_position(fake_client, tmp_logs, sample_prediction):
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "PLACED"
    fake_client.place_order.assert_called_once()
    assert position_registry.is_held(sample_prediction["market_id"])

    # trade row written
    with open(trades_path()) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    assert len(rows) == 1
    assert rows[0]["market_id"] == sample_prediction["market_id"]
    assert rows[0]["status"] == "PLACED"


def test_blocks_when_cooldown_active(fake_client, tmp_logs, sample_prediction):
    import position_registry
    from freezegun import freeze_time

    with freeze_time("2026-04-17 10:00:00"):
        position_registry.add_position(
            market_id=sample_prediction["market_id"], question="Q?",
            side="YES", entry_price=0.5, size=100, p_model_at_entry=0.6,
            expires_at="2026-12-31T00:00:00Z",
        )
        position_registry.remove_position(sample_prediction["market_id"], reason="resolved_1")

        result = execute.execute_prediction(sample_prediction)
        assert result["status"] == "BLOCKED"
        assert "COOLDOWN" in result["reason"]
        fake_client.place_order.assert_not_called()


def test_blocks_when_risk_check_fails(fake_client, tmp_logs, sample_prediction):
    sample_prediction["p_model"] = 0.50   # edge becomes 0.01, below min_edge 0.04
    sample_prediction["edge"] = 0.01
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert any("EDGE" in f for f in result.get("failures", []))


def test_blocks_when_market_closes_too_far_out(fake_client, tmp_logs, sample_prediction):
    """Execute must refuse markets whose closeTime is further out than MAX_DAYS_TO_RESOLUTION.

    Regression for the 2026-04-18 long-horizon incident: two cloud runs locked
    ~M$275 into markets resolving in 73d-1,718d, tying up capital for months.
    """
    fake_client.get_market_close_time.return_value = (
        datetime.now(timezone.utc) + timedelta(days=execute.MAX_DAYS_TO_RESOLUTION + 1)
    )
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "CLOSE_TOO_FAR" in result["reason"]
    fake_client.place_order.assert_not_called()


def test_blocks_when_close_time_missing(fake_client, tmp_logs, sample_prediction):
    fake_client.get_market_close_time.return_value = None
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "NO_CLOSE_TIME" in result["reason"]
    fake_client.place_order.assert_not_called()


def test_blocks_when_order_not_filled(fake_client, tmp_logs, sample_prediction):
    """A Manifold response with isFilled=False must not create a position.

    Regression for the 2026-04-17 ghost-position incident: the bot placed
    limit orders at market price that never filled, but active_positions.json
    still counted them as held. Now we require an actual fill before the
    registry write.
    """
    fake_client.place_order.return_value = {
        "id": "bet_pending", "betId": "bet_pending",
        "isFilled": False, "amount": 0, "shares": 0,
    }
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "NOT_FILLED" in result["reason"]
    assert not position_registry.is_held(sample_prediction["market_id"])


# ---- prediction logging guardrail ----
# Regression for the 2026-04-20 incident: cloud Claude was told to call
# log_prediction() itself and skipped 4 of 6 calls in one run (including the
# PLACED l5ttgczEut), leaving calibration blind. execute.py now logs
# deterministically for every code path.

def _read_preds_rows():
    from scripts.log_paths import predictions_path
    with open(predictions_path()) as f:
        return [json.loads(line) for line in f if line.strip()]


def test_placed_prediction_writes_predictions_row(fake_client, tmp_logs, sample_prediction):
    execute.execute_prediction(sample_prediction)
    rows = _read_preds_rows()
    assert len(rows) == 1
    assert rows[0]["market_id"] == sample_prediction["market_id"]
    assert rows[0]["p_model"] == sample_prediction["p_model"]


def test_skipped_prediction_writes_predictions_row(fake_client, tmp_logs, sample_prediction):
    sample_prediction["skip_trade"] = True
    sample_prediction["skip_reason"] = "Edge too small"
    execute.execute_prediction(sample_prediction)
    rows = _read_preds_rows()
    assert len(rows) == 1
    assert rows[0]["market_id"] == sample_prediction["market_id"]
    assert rows[0]["skip_trade"] is True


def test_blocked_prediction_writes_predictions_row(fake_client, tmp_logs, sample_prediction):
    fake_client.get_market_price.return_value = 0.55  # slippage blocks it
    execute.execute_prediction(sample_prediction)
    rows = _read_preds_rows()
    assert len(rows) == 1
    assert rows[0]["market_id"] == sample_prediction["market_id"]


def test_prediction_logging_is_idempotent(fake_client, tmp_logs, sample_prediction):
    """If Claude upstream or a retry already logged the same open prediction,
    execute.py must not duplicate it. log_prediction dedups on open market_id."""
    from scripts.calibration import log_prediction

    log_prediction(sample_prediction)  # simulate Claude pre-logging
    execute.execute_prediction(sample_prediction)
    rows = _read_preds_rows()
    assert len(rows) == 1


def test_prediction_row_includes_close_time(fake_client, tmp_logs, sample_prediction):
    """Prediction row must carry the market close_time (ISO string) so the
    dashboard can show each prediction's ending date without extra API calls."""
    close_dt = datetime(2026, 5, 10, 12, 0, tzinfo=timezone.utc)
    fake_client.get_market_close_time.return_value = close_dt
    execute.execute_prediction(sample_prediction)
    rows = _read_preds_rows()
    assert len(rows) == 1
    assert rows[0].get("close_time") == close_dt.isoformat()


def test_prediction_row_close_time_missing_when_client_returns_none(
    fake_client, tmp_logs, sample_prediction
):
    """When the platform can't provide a close_time, the row should still be
    written — close_time is either absent or an empty string."""
    fake_client.get_market_close_time.return_value = None
    execute.execute_prediction(sample_prediction)
    rows = _read_preds_rows()
    assert len(rows) == 1
    assert not rows[0].get("close_time")
