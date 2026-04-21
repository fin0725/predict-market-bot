"""
=============================================================
  PolyBot — Routine start wrapper (cloud + local)
=============================================================
  Deterministic setup for a trading cycle. Writes `state/run/*`
  files that Claude reads in the next prompt step.

  Invariant: all state mutations happen here, never from Claude's
  tool use. Claude only writes state/run/preds.json and lessons.json.
=============================================================
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

RUN_DIR = "state/run"
STATUS_PATH = "state/run/status.json"


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_json(path: str, obj: Any) -> None:
    """Temp-file + rename so partial writes never leak to a reader."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, default=str)
    os.replace(tmp, path)


def write_status(state: str, **extra) -> None:
    payload: Dict[str, Any] = {"state": state, **extra}
    if "run_start" not in payload:
        payload["run_start"] = _utc_iso()
    _atomic_write_json(STATUS_PATH, payload)


def wipe_and_init_run_dir() -> None:
    """First action of every run: delete state/run/ and recreate it with
    INITIALIZING status. Prevents stale READY files from being mistaken
    for fresh output of the current run."""
    if os.path.isdir(RUN_DIR):
        shutil.rmtree(RUN_DIR)
    os.makedirs(RUN_DIR, exist_ok=True)
    write_status("INITIALIZING")


def _check_kill_switch() -> str | None:
    """Return a DISABLED reason string if the kill switch is tripped, else None."""
    if os.path.exists("STOP"):
        return "STOP file present"
    if os.environ.get("POLYBOT_DISABLED") == "1":
        return "POLYBOT_DISABLED=1"
    return None


def main() -> int:
    try:
        wipe_and_init_run_dir()

        reason = _check_kill_switch()
        if reason:
            write_status("DISABLED", reason=reason)
            print(f"[ROUTINE-START] DISABLED: {reason}")
            return 0

        if not os.environ.get("MANIFOLD_API_KEY"):
            write_status("FAILED", reason="MANIFOLD_API_KEY missing")
            print("[ROUTINE-START] FAILED: MANIFOLD_API_KEY missing")
            return 1

        return 0
    except Exception:
        traceback.print_exc()
        try:
            write_status("FAILED", reason=traceback.format_exc(limit=5))
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
