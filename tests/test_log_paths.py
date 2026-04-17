"""Tests for monthly log path resolution."""
from datetime import datetime, timezone

from freezegun import freeze_time

from scripts.log_paths import (
    current_month_dir,
    predictions_path,
    trades_path,
    summary_csv_path,
    pending_postmortems_path,
    performance_md_path,
    failure_log_path,
    archive_dir,
)


@freeze_time("2026-04-17")
def test_current_month_dir():
    assert current_month_dir() == "state/2026-04"


@freeze_time("2026-04-17")
def test_predictions_path():
    assert predictions_path() == "state/2026-04/predictions.jsonl"


@freeze_time("2026-04-17")
def test_trades_path():
    assert trades_path() == "state/2026-04/trades.jsonl"


def test_summary_csv_path():
    assert summary_csv_path() == "logs/predictions_summary.csv"


def test_pending_postmortems_path():
    assert pending_postmortems_path() == "state/pending_postmortems.jsonl"


def test_performance_md_path():
    assert performance_md_path() == "state/performance.md"


def test_failure_log_path():
    assert failure_log_path() == "references/failure_log.md"


def test_archive_dir():
    assert archive_dir() == "state/archive"
