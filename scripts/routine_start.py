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
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

RUN_DIR = "state/run"
STATUS_PATH = "state/run/status.json"
MARKER_PATH = "state/run_in_progress.marker"
MARKER_TTL_SECONDS = 2 * 3600


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_git(*args: str, check: bool = True, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], check=check, capture_output=True, text=True, cwd=cwd
    )


# Transient git-over-HTTP errors that warrant a retry. The cloud routine
# environment occasionally drops the sideband mid-push (HTTP/2 multiplexing
# bug) — surfaces as "send-pack: unexpected disconnect" / "the remote end
# hung up unexpectedly". Forcing HTTP/1.1 + a larger postBuffer mitigates;
# a small retry budget covers the rest.
_TRANSIENT_PUSH_PATTERNS = (
    "send-pack: unexpected disconnect",
    "the remote end hung up unexpectedly",
    "RPC failed",
    "early EOF",
)


def _push_master_with_retry(max_attempts: int = 3) -> subprocess.CompletedProcess:
    """`git push origin HEAD:master` with HTTP/1.1 forced and retry on
    transient transport errors. Returns the final CompletedProcess."""
    last: subprocess.CompletedProcess | None = None
    for attempt in range(1, max_attempts + 1):
        push = _run_git(
            "-c", "http.version=HTTP/1.1",
            "-c", "http.postBuffer=524288000",
            "push", "origin", "HEAD:master",
            check=False,
        )
        last = push
        if push.returncode == 0:
            return push
        stderr = push.stderr or ""
        if not any(p in stderr for p in _TRANSIENT_PUSH_PATTERNS):
            return push  # non-transient → fail fast
        if attempt < max_attempts:
            time.sleep(2 * attempt)  # 2s, 4s
    assert last is not None
    return last


def _marker_age_seconds(path: str) -> float | None:
    try:
        return datetime.now(timezone.utc).timestamp() - os.path.getmtime(path)
    except OSError:
        return None


def is_cloud_workspace() -> bool:
    """Detect whether we're running inside Anthropic's Claude Code Routines
    cloud workspace, where origin is rewritten to a local proxy that denies
    pushes to master. Laptop runs (origin pointing at github.com) push
    normally.

    The proxy URL pattern observed: http://local_proxy@127.0.0.1:<port>/git/...
    """
    r = _run_git("remote", "get-url", "origin", check=False)
    url = (r.stdout or "").strip()
    return "local_proxy" in url or "127.0.0.1" in url


def acquire_lock(dry_run: bool = False) -> Dict[str, Any]:
    """Attempt to acquire the run marker.

    Returns {"acquired": True} on success.
    Returns {"acquired": False, "reason": "..."} if a recent marker is
    already present (another run is in flight or recently finished).

    Two modes, picked by `is_cloud_workspace()`:

    LAPTOP MODE (origin = github.com): the classic git-push-race lock.
    Pull-rebase, write+commit marker, push to master. Push success takes
    the lock; rejection = race lost (rolled back via HEAD~1).

    CLOUD MODE (origin = local_proxy@127.0.0.1): the platform proxy refuses
    pushes to master, so the push-race mechanism is unusable. Instead we
    rely on the marker file's embedded timestamp (read via
    `_marker_age_seconds_from_content`) — the marker is auto-pushed by the
    platform on its session branch, then synced to master via GitHub
    Actions (.github/workflows/sync-master.yml). If two cloud sessions
    fire within the TTL window the lock cannot prevent both from running;
    accepted risk given 6h cron cadence and rare manual triggers.

    When dry_run=True: never pushes, never commits."""
    # Pull-rebase so we see the latest marker + any concurrent commits.
    # --autostash tucks away any local modifications so pull --rebase never
    # aborts on a dirty working tree (safe for both cloud and local runs).
    _run_git("pull", "--rebase", "--autostash", "origin", "master", check=False)

    cloud = is_cloud_workspace()

    # Marker age check. In CLOUD mode the file's mtime reflects checkout
    # time (not commit time), so we read the embedded ISO timestamp from
    # the marker file content. In LAPTOP mode we keep the legacy mtime
    # check for backward compatibility with existing tests.
    age = (
        _marker_age_seconds_from_content(MARKER_PATH)
        if cloud
        else _marker_age_seconds(MARKER_PATH)
    )
    if age is not None and age < MARKER_TTL_SECONDS:
        return {
            "acquired": False,
            "reason": f"another run active (marker {int(age)}s old, < {MARKER_TTL_SECONDS}s TTL)",
        }

    # Write fresh marker.
    os.makedirs("state", exist_ok=True)
    with open(MARKER_PATH, "w", encoding="utf-8") as f:
        f.write(_utc_iso() + "\n")

    if cloud:
        # No commit, no push — platform auto-commits + auto-pushes the
        # session branch at end-of-run, then GH Action syncs master.
        if dry_run:
            try:
                os.remove(MARKER_PATH)
            except FileNotFoundError:
                pass
            return {"acquired": True, "dry_run": True}
        return {"acquired": True}

    # LAPTOP MODE: classic git-push race.
    _run_git("add", MARKER_PATH)
    _run_git("commit", "-m", f"lock: run starting {_utc_iso()}", "--", MARKER_PATH)

    if dry_run:
        _drop_marker_commit()
        return {"acquired": True, "dry_run": True}

    push = _run_git("push", "origin", "HEAD:master", check=False)
    if push.returncode != 0:
        _drop_marker_commit()
        return {"acquired": False, "reason": "lock race lost (push rejected)"}

    return {"acquired": True}


def _marker_age_seconds_from_content(path: str) -> float | None:
    """Read the marker file's embedded ISO timestamp and compute age.
    Used in cloud mode where file mtime reflects checkout time, not
    commit time. Returns None if file missing or content invalid (caller
    treats as "no marker present")."""
    try:
        with open(path, encoding="utf-8") as f:
            ts_str = f.read().strip()
        ts = datetime.fromisoformat(ts_str)
        return (datetime.now(timezone.utc) - ts).total_seconds()
    except (FileNotFoundError, ValueError):
        return None


def _gather_push_diagnostics() -> Dict[str, str]:
    """Capture cloud-workspace git state on push-failure to diagnose
    the persistent 'send-pack disconnect / Everything up-to-date'
    sequence. Read-only; safe to call after any push attempt."""

    def _safe(*args: str) -> str:
        try:
            r = _run_git(*args, check=False)
            return ((r.stdout or "") + (r.stderr or "")).strip()
        except Exception as e:  # noqa: BLE001
            return f"<error: {e}>"

    return {
        "remote_v": _safe("remote", "-v"),
        "config_remote_origin": _safe("config", "--get-regexp", r"^remote\.origin\."),
        "config_push_default": _safe("config", "--get", "push.default"),
        "config_branch": _safe("config", "--get-regexp", r"^branch\."),
        "current_branch": _safe("rev-parse", "--abbrev-ref", "HEAD"),
        "head_sha": _safe("rev-parse", "HEAD"),
        "ls_remote_master": _safe("ls-remote", "origin", "refs/heads/master"),
        "ls_remote_head_branch": _safe("ls-remote", "origin", "refs/heads/claude/*"),
        "log_local_vs_remote": _safe("log", "--oneline", "-3", "origin/master..HEAD"),
        "env_git": "\n".join(
            f"{k}={v}" for k, v in sorted(os.environ.items())
            if k.startswith("GIT") or k.startswith("GH_") or k in ("HOME", "USER")
        ),
    }


def _drop_marker_commit() -> None:
    """Undo our just-made marker commit while preserving any unrelated
    working-tree edits the developer may have in progress.

    Uses --mixed (not --hard) so the developer's WIP edits survive. The marker
    file itself is deleted explicitly because it was created by THIS function
    call's own write, and leaving it on disk would confuse the next run's
    marker-age check."""
    _run_git("reset", "--mixed", "HEAD~1")
    try:
        os.remove(MARKER_PATH)
    except FileNotFoundError:
        pass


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


def _configure_git_identity() -> None:
    _run_git("config", "user.email", "polybot@noreply.local", check=False)
    _run_git("config", "user.name", "PolyBot Routine", check=False)


def _run_resolve() -> Dict[str, Any]:
    from resolve import run_resolve
    return run_resolve()


def _sync_bankroll() -> Dict[str, Any]:
    """Reconcile state/bankroll.json against Manifold's real balance.

    Defence against silent drift: if resolve.py missed a Manifold-side
    settlement, local cash undercounts and the drawdown gate can falsely
    freeze trading (the 2026-04-29 → 2026-05-13 14-day freeze was this exact
    failure mode). Fails soft — any API error leaves state untouched.
    """
    from bankroll import sync_bankroll_from_manifold
    from clients.factory import get_client
    try:
        client = get_client()
        return sync_bankroll_from_manifold(client)
    except Exception as exc:
        return {"synced": False, "error": f"client init failed: {exc}"}


def _run_pending_actions() -> Dict[str, Any]:
    from scripts.process_pending_actions import run
    return run()


def _run_scan() -> list:
    from scanner import run_scan
    return run_scan(top=8)


def _load_postmortems() -> list:
    from scripts.postmortem_writer import load_pending
    return load_pending()


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="PolyBot routine start wrapper")
    parser.add_argument("--dry-run", action="store_true",
                        help="Validate + setup without network calls or pushing")
    args, _ = parser.parse_known_args()
    dry_run: bool = args.dry_run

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

        _configure_git_identity()

        lock = acquire_lock(dry_run=dry_run)
        if not lock["acquired"]:
            extras = {k: v for k, v in lock.items() if k not in ("acquired", "reason")}
            write_status("DISABLED", reason=lock["reason"], **extras)
            print(f"[ROUTINE-START] DISABLED: {lock['reason']}")
            if extras:
                print(f"[ROUTINE-START] diagnostics: {extras}")
            return 0

        if dry_run:
            # Skip all network/IO steps; write empty stubs so finish --dry-run
            # has consumable input files.
            _atomic_write_json("state/run/markets.json", [])
            _atomic_write_json("state/run/pending_postmortems.json", [])
            write_status(
                "READY",
                markets_count=0,
                postmortems_count=0,
                resolve_summary={},
                pending_actions_summary={},
                dry_run=True,
            )
            print("[ROUTINE-START] READY (dry-run) — 0 markets, 0 postmortems")
            return 0

        resolve_summary = _run_resolve()
        bankroll_sync = _sync_bankroll()
        pending_summary = _run_pending_actions()
        markets = _run_scan()
        postmortems = _load_postmortems()

        _atomic_write_json("state/run/markets.json", markets)
        _atomic_write_json("state/run/pending_postmortems.json", postmortems)

        if bankroll_sync.get("synced") and abs(bankroll_sync.get("delta", 0)) > 0.01:
            print(
                f"[ROUTINE-START] bankroll synced: {bankroll_sync['previous_bankroll']:.2f} "
                f"→ {bankroll_sync['new_bankroll']:.2f} (Δ {bankroll_sync['delta']:+.2f})"
            )
        elif not bankroll_sync.get("synced"):
            print(f"[ROUTINE-START] bankroll sync skipped: {bankroll_sync.get('error', 'unknown')}")

        write_status(
            "READY",
            markets_count=len(markets),
            postmortems_count=len(postmortems),
            resolve_summary=resolve_summary,
            bankroll_sync=bankroll_sync,
            pending_actions_summary=pending_summary,
        )
        print(f"[ROUTINE-START] READY — {len(markets)} markets, {len(postmortems)} postmortems")
        return 0

    except Exception:
        tb = traceback.format_exc()
        traceback.print_exc()
        try:
            write_status("FAILED", reason=tb)
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
