"""Centralized log & state path resolution. All other modules import from here.

Persisted artifacts (committed for cloud-routine state continuity) live under
`state/`. Transient / derived / noise files live under `logs/` (gitignored).
"""
import os
from datetime import datetime, timezone


def current_month_dir() -> str:
    return f"state/{datetime.now(timezone.utc).strftime('%Y-%m')}"


def predictions_path() -> str:
    return os.path.join(current_month_dir(), "predictions.jsonl")


def trades_path() -> str:
    return os.path.join(current_month_dir(), "trades.jsonl")


def summary_csv_path() -> str:
    return "logs/predictions_summary.csv"


def pending_postmortems_path() -> str:
    return "state/pending_postmortems.jsonl"


def performance_md_path() -> str:
    return "state/performance.md"


def failure_log_path() -> str:
    return "references/failure_log.md"


def archive_dir() -> str:
    return "state/archive"


def ensure_current_month_dir() -> str:
    """Create the current month directory if missing and return its path."""
    path = current_month_dir()
    os.makedirs(path, exist_ok=True)
    return path
