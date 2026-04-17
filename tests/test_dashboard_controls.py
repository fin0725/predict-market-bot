"""Tests for dashboard control actions."""
import json
import os
import time

import pytest
from freezegun import freeze_time

from dashboard.controls import (
    stop_bot,
    resume_bot,
    request_force_scan,
    enqueue_close_position,
    PENDING_ACTIONS_PATH,
    TRIGGER_NOW_PATH,
    STOP_PATH,
    SCAN_RATELIMIT_SECONDS,
    is_scan_rate_limited,
)


def test_stop_bot_creates_stop_file(tmp_logs):
    stop_bot()
    assert os.path.exists(STOP_PATH)


def test_resume_bot_removes_stop_file(tmp_logs):
    open(STOP_PATH, "w").close()
    resume_bot()
    assert not os.path.exists(STOP_PATH)


def test_resume_bot_noop_when_stop_absent(tmp_logs):
    resume_bot()  # should not raise
    assert not os.path.exists(STOP_PATH)


def test_request_force_scan_creates_trigger_file(tmp_logs):
    request_force_scan()
    assert os.path.exists(TRIGGER_NOW_PATH)


def test_force_scan_rate_limited(tmp_logs):
    with freeze_time("2026-04-17 10:00:00"):
        request_force_scan()
        assert is_scan_rate_limited() is True

    with freeze_time("2026-04-17 10:05:00"):
        # Still within 10-minute window
        assert is_scan_rate_limited() is True

    with freeze_time("2026-04-17 10:11:00"):
        assert is_scan_rate_limited() is False


def test_enqueue_close_position_appends_jsonl(tmp_logs):
    enqueue_close_position(market_id="m1", reason="manual review")
    enqueue_close_position(market_id="m2", reason="bad signal")
    with open(PENDING_ACTIONS_PATH) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    assert len(rows) == 2
    assert rows[0]["action"] == "close_position"
    assert rows[0]["market_id"] == "m1"
    assert rows[1]["market_id"] == "m2"
