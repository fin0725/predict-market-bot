"""
Monthly log rotation: gzip previous months' jsonl files and move to state/archive/.
Current month is left untouched. Idempotent — safe to run multiple times.

Run via cron on the 1st of each month, or manually:
  python rotate_logs.py
"""
import gzip
import os
import shutil
from datetime import datetime, timezone

from scripts.log_paths import archive_dir, current_month_dir


def rotate_previous_months() -> None:
    state_root = current_month_dir().split("/")[0]   # "state"
    if not os.path.isdir(state_root):
        return
    os.makedirs(archive_dir(), exist_ok=True)
    current = current_month_dir().split("/")[-1]   # e.g. "2026-04"

    for entry in sorted(os.listdir(state_root)):
        path = os.path.join(state_root, entry)
        if not os.path.isdir(path):
            continue
        if entry == current or entry == "archive":
            continue
        # entry looks like "YYYY-MM"
        for fname in os.listdir(path):
            if not fname.endswith(".jsonl"):
                continue
            src = os.path.join(path, fname)
            dst = os.path.join(archive_dir(), f"{entry}-{fname}.gz")
            if os.path.exists(dst):
                # Already archived; just remove the source
                os.remove(src)
                continue
            with open(src, "rb") as f_in, gzip.open(dst, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)
            os.remove(src)
        # Clean up empty month dir
        try:
            os.rmdir(path)
        except OSError:
            pass


if __name__ == "__main__":
    rotate_previous_months()
    print(f"[ROTATE] Done at {datetime.now(timezone.utc).isoformat()}")
