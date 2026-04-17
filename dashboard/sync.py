"""Background git-pull so the local dashboard reflects cloud Routine commits.

Cloud runs push fresh state to the remote at the end of each 6h cycle. The
dashboard polls `git pull --ff-only` on an interval and surfaces the result
so the operator can tell when the view was last refreshed.

Failure modes (network down, no remote yet, non-ff divergence) are surfaced,
never fatal — the dashboard keeps serving whatever state is already on disk.
"""
import asyncio
import subprocess
from datetime import datetime, timezone
from typing import Dict, Optional

_STATE: Dict = {"status": "never", "at": None, "message": ""}


def _reset_state_for_tests() -> None:
    _STATE["status"] = "never"
    _STATE["at"] = None
    _STATE["message"] = ""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _has_remote() -> bool:
    r = subprocess.run(
        ["git", "remote"], capture_output=True, text=True, check=False, timeout=5
    )
    return bool(r.stdout.strip())


def pull_once() -> Dict:
    """Attempt a single `git pull --ff-only`. Updates module state and returns it."""
    if not _has_remote():
        _STATE.update(
            status="no_remote",
            at=_utc_now(),
            message="No git remote configured",
        )
        return dict(_STATE)

    r = subprocess.run(
        ["git", "pull", "--ff-only"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if r.returncode == 0:
        _STATE.update(status="ok", at=_utc_now(), message=r.stdout.strip())
    else:
        _STATE.update(
            status="error",
            at=_utc_now(),
            message=(r.stderr or r.stdout).strip() or f"git exited {r.returncode}",
        )
    return dict(_STATE)


def get_last_sync() -> Dict:
    return dict(_STATE)


async def background_loop(interval_seconds: int = 60) -> None:
    """Run pull_once every interval. Swallows any exception from pull_once."""
    while True:
        try:
            pull_once()
        except Exception as e:  # pragma: no cover - defensive; pull_once never raises
            _STATE.update(
                status="error", at=_utc_now(), message=f"loop error: {e!r}"
            )
        await asyncio.sleep(interval_seconds)
