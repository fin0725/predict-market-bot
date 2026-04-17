"""Tests for monthly log rotation."""
import gzip
import json
import os

from freezegun import freeze_time

from rotate_logs import rotate_previous_months
from scripts.log_paths import archive_dir


def _write_lines(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        for line in lines:
            f.write(line + "\n")


@freeze_time("2026-04-17")
def test_rotate_compresses_previous_month(tmp_logs):
    _write_lines("state/2026-03/predictions.jsonl", [json.dumps({"x": 1})])
    _write_lines("state/2026-03/trades.jsonl", [json.dumps({"y": 2})])
    _write_lines("state/2026-04/predictions.jsonl", [json.dumps({"x": 3})])

    rotate_previous_months()

    # March files moved to archive as gzipped
    assert os.path.exists(f"{archive_dir()}/2026-03-predictions.jsonl.gz")
    assert os.path.exists(f"{archive_dir()}/2026-03-trades.jsonl.gz")
    # April untouched
    assert os.path.exists("state/2026-04/predictions.jsonl")
    # Original March files removed
    assert not os.path.exists("state/2026-03/predictions.jsonl")


@freeze_time("2026-04-17")
def test_rotate_is_idempotent(tmp_logs):
    _write_lines("state/2026-03/predictions.jsonl", [json.dumps({"x": 1})])
    rotate_previous_months()
    rotate_previous_months()  # second call no-op

    archived = f"{archive_dir()}/2026-03-predictions.jsonl.gz"
    assert os.path.exists(archived)
    with gzip.open(archived, "rt") as f:
        content = f.read()
    assert "x" in content


@freeze_time("2026-04-17")
def test_rotate_preserves_current_month(tmp_logs):
    _write_lines("state/2026-04/predictions.jsonl", [json.dumps({"x": 1})])
    rotate_previous_months()
    assert os.path.exists("state/2026-04/predictions.jsonl")
