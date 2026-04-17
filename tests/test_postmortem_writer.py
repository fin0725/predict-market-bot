"""Tests for the post-mortem writer helpers."""
import json
import os

import pytest

from scripts.postmortem_writer import (
    load_pending,
    clear_pending,
    append_failure_row,
    classify_category,
)
from scripts.log_paths import pending_postmortems_path, failure_log_path


def _write_pending(rows):
    os.makedirs(os.path.dirname(pending_postmortems_path()), exist_ok=True)
    with open(pending_postmortems_path(), "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_load_pending_returns_empty_when_no_file(tmp_logs):
    assert load_pending() == []


def test_load_pending_reads_jsonl(tmp_logs):
    _write_pending([
        {"market_id": "m1", "predicted": 0.8, "actual": 0},
        {"market_id": "m2", "predicted": 0.7, "actual": 0},
    ])
    rows = load_pending()
    assert len(rows) == 2
    assert rows[0]["market_id"] == "m1"


def test_clear_pending_removes_file(tmp_logs):
    _write_pending([{"market_id": "m1"}])
    clear_pending()
    assert not os.path.exists(pending_postmortems_path())


def test_classify_category_bad_prediction_for_high_confidence_loss():
    cat = classify_category({"confidence": "HIGH", "predicted": 0.85, "actual": 0})
    assert cat == "bad_prediction"


def test_classify_category_external_shock_for_close_to_market():
    cat = classify_category({"confidence": "MEDIUM", "predicted": 0.55, "actual": 0,
                             "p_market_at_pred": 0.5})
    assert cat == "external_shock"


def test_append_failure_row_writes_table_row(tmp_logs):
    os.makedirs("references", exist_ok=True)
    open(failure_log_path(), "w").close()
    append_failure_row(
        date="2026-04-12",
        question="Will GPT-5 launch by May?",
        predicted=0.78,
        outcome=0,
        loss=-250,
        category="bad_prediction",
        lesson="Anchored on hype tweets without checking official timelines.",
    )
    body = open(failure_log_path()).read()
    assert "GPT-5" in body
    assert "bad_prediction" in body
    assert "0.78" in body
