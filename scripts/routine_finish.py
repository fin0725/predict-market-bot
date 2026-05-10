"""
=============================================================
  PolyBot — Routine finish wrapper
=============================================================
  Consumes Claude's prediction + lesson JSON, validates, runs
  execute.py per prediction, processes post-mortems, sends
  notifications, commits state, pushes, and releases the lock.

  Every terminal path commits + pushes so the remote is always
  in sync (critical for releasing the run marker on SCHEMA_FAIL).
=============================================================
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from scripts.postmortem_writer import append_failure_row, load_pending
from scripts.log_paths import pending_postmortems_path
from scripts.routine_schemas import validate_predictions, validate_lessons

PREDS_PATH = "state/run/preds.json"
LESSONS_PATH = "state/run/lessons.json"
STATUS_PATH = "state/run/status.json"
REPORT_PATH = "state/run/report.json"
MARKER_PATH = "state/run_in_progress.marker"

ALLOWLIST = ["state/", "references/failure_log.md"]


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_git(*args, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], check=check, capture_output=True, text=True)


# See routine_start._push_master_with_retry — same transient-failure mitigation.
_TRANSIENT_PUSH_PATTERNS = (
    "send-pack: unexpected disconnect",
    "the remote end hung up unexpectedly",
    "RPC failed",
    "early EOF",
)


def _push_master_with_retry(max_attempts: int = 3) -> subprocess.CompletedProcess:
    """`git push origin HEAD:master` with HTTP/1.1 forced and retry on
    transient transport errors. Non-transient failures (e.g. non-fast-forward)
    return immediately so the caller's rebase-retry path can run."""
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
        if not any(p in (push.stderr or "") for p in _TRANSIENT_PUSH_PATTERNS):
            return push
        if attempt < max_attempts:
            time.sleep(2 * attempt)
    assert last is not None
    return last


def _path_allowed(path: str, allowlist: List[str]) -> bool:
    """A path is allowed if it starts with any allowlist prefix (directory
    prefix must end with /)."""
    for entry in allowlist:
        if entry.endswith("/"):
            if path.startswith(entry):
                return True
        else:
            if path == entry:
                return True
    return False


def _parse_porcelain(out: str) -> List[Tuple[str, str]]:
    """Parse `git status --porcelain=v1 -z` output into (status_code, path).

    Format is NUL-separated. Each entry is "XY path" (two-char status + space
    + path). Rename/copy entries (R/C index flag) are followed by an extra NUL
    token containing the original path, which we skip — we only care about the
    *new* path for scrub purposes.
    """
    entries: List[Tuple[str, str]] = []
    tokens = out.split("\0")
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        # Format: "XY path" where X=index, Y=worktree
        code = tok[:2]
        path = tok[3:]
        entries.append((code, path))
        # Rename (R) or copy (C) in index flag: next NUL token is orig path
        if code[0] in ("R", "C"):
            i += 1  # skip the original path token
    return entries


def scrub_working_tree(allowlist: List[str], dry_run: bool = False) -> Dict[str, Any]:
    """Clean the working tree of all disallowed changes so the next
    `git pull --rebase` won't abort.

    Classes (per `git status --porcelain`):
      - ` M`, `M `, `MM`  modified tracked       → unstage + restore from HEAD
      - `A `, `AM`        newly added            → unstage only (not in HEAD)
      - `R `, `C `        rename/copy in index   → unstage (new path not in HEAD)
      - ` D`, `D `        deleted tracked        → unstage + restore from HEAD
      - `??`              untracked              → ignored on disk, logged

    Iterates up to 4 times to handle cascading effects (e.g. unstaging a
    rename exposes the original path as a worktree deletion on the next pass).

    When dry_run=True: short-circuits immediately without touching git.

    When POLYBOT_DEV_MODE=1 in env: also short-circuits, so a developer
    editing .py / tests / config files locally doesn't have their WIP wiped
    by a routine cycle that fired in parallel. The cloud routine never has
    this var set, so cloud-side scrub remains strict.
    """
    if dry_run:
        return {"restored_files": [], "untracked_files_ignored": [], "dry_run": True}

    if os.environ.get("POLYBOT_DEV_MODE") == "1":
        return {
            "restored_files": [],
            "untracked_files_ignored": [],
            "dev_mode_skipped": True,
        }

    restored: List[Dict[str, str]] = []
    untracked: List[str] = []

    for _pass in range(4):
        porcelain = _run_git("status", "--porcelain=v1", "-z", check=False).stdout
        entries = _parse_porcelain(porcelain)

        made_change = False
        for code, path in entries:
            if _path_allowed(path, allowlist):
                continue

            index_flag = code[0]
            work_flag = code[1] if len(code) > 1 else " "

            if code == "??":
                if path not in untracked:
                    untracked.append(path)
                continue

            made_change = True

            # Unstage first (always safe even if not staged)
            if index_flag != " ":
                _run_git("restore", "--staged", path, check=False)

            # Restore working tree from HEAD only if HEAD has the path
            if index_flag in ("A", "R", "C"):
                # Newly added / renamed / copied — HEAD does not have this path
                restored.append({"path": path, "action": "unstage_newly_added"})
                continue

            if index_flag == "D" or work_flag == "D":
                _run_git("checkout", "HEAD", "--", path, check=False)
                restored.append({"path": path, "action": "restore_deleted"})
                continue

            if index_flag == "M" or work_flag == "M":
                _run_git("checkout", "HEAD", "--", path, check=False)
                restored.append({"path": path, "action": "restore_tracked"})
                continue

            # Any other code — unknown status. Don't crash; log as untracked so
            # the operator notices in the report.
            untracked.append(path)

        if not made_change:
            break

    return {"restored_files": restored, "untracked_files_ignored": untracked}


def commit_and_push(dry_run: bool = False) -> Dict[str, Any]:
    """Scrub disallowed changes, stage the allowlist, commit if non-empty,
    push with one rebase-retry on rejection.

    Returns {"committed": bool, "pushed": bool, "retries": int, "scrub": {...}}.

    When dry_run=True: returns a stub immediately WITHOUT calling
    scrub_working_tree (critical — scrub itself mutates the working tree).
    """
    if dry_run:
        return {
            "committed": False,
            "pushed": False,
            "retries": 0,
            "scrub": {"dry_run": True, "restored_files": [], "untracked_files_ignored": []},
        }

    scrub_summary = scrub_working_tree(ALLOWLIST)

    # Stage allowlisted paths
    for entry in ALLOWLIST:
        if entry.endswith("/"):
            _run_git("add", "--", entry, check=False)
        else:
            # Only stage individual files that exist
            if os.path.exists(entry):
                _run_git("add", "--", entry, check=False)

    # Empty diff → nothing to commit
    diff = _run_git("diff", "--cached", "--quiet", check=False)
    if diff.returncode == 0:
        return {
            "committed": False, "pushed": False, "retries": 0,
            "scrub": scrub_summary,
        }

    _run_git("commit", "-m", f"routine run {_utc_iso()}")

    # In CLOUD mode (Claude Code Routines workspace), origin is rewritten
    # to a local proxy that denies pushes to master. The platform itself
    # auto-pushes the session branch at end-of-run; .github/workflows/
    # sync-master.yml then fast-forwards master from that branch. So we
    # don't even attempt the master push in cloud mode.
    cloud = _is_cloud_workspace()
    if cloud:
        return {
            "committed": True,
            "pushed": False,
            "retries": 0,
            "scrub": scrub_summary,
            "cloud_mode": True,
        }

    # LAPTOP MODE: classic master push with one rebase-retry on
    # non-fast-forward. --autostash ensures pull --rebase doesn't abort
    # on any local dirty state.
    push = _push_master_with_retry()
    retries = 0
    if push.returncode != 0:
        _run_git("pull", "--rebase", "--autostash", "origin", "master", check=False)
        push = _push_master_with_retry()
        retries = 1

    return {
        "committed": True,
        "pushed": push.returncode == 0,
        "retries": retries,
        "scrub": scrub_summary,
    }


def _is_cloud_workspace() -> bool:
    """Same detection logic as routine_start.is_cloud_workspace —
    duplicated here to avoid a cross-module import in this script."""
    r = _run_git("remote", "get-url", "origin", check=False)
    url = (r.stdout or "").strip()
    return "local_proxy" in url or "127.0.0.1" in url


def _atomic_write_json(path: str, obj: Any) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, default=str)
    os.replace(tmp, path)


def _read_json_or_none(path: str) -> Any:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return "__UNPARSEABLE__"


def _release_marker() -> None:
    if os.path.exists(MARKER_PATH):
        os.remove(MARKER_PATH)


def _notify_anomaly(message: str) -> None:
    try:
        from scripts.notify import notify
        notify(
            title="PolyBot - Anomaly",
            body=message[:500],
            priority="default",
            tags=["warning"],
        )
    except Exception:
        pass


def _handle_schema_fail(errors: List[str], run_start: str, dry_run: bool = False) -> int:
    """SCHEMA_FAIL: release marker, write report, commit+push, notify, exit 1."""
    _release_marker()
    report = {
        "state": "SCHEMA_FAIL",
        "run_start": run_start,
        "run_finish": _utc_iso(),
        "errors": errors,
        "execute_ran": False,
        "marker_released": True,
    }
    _atomic_write_json(REPORT_PATH, report)
    _notify_anomaly(f"SCHEMA_FAIL: {len(errors)} errors; first: {errors[0] if errors else 'none'}")
    if not dry_run:
        commit_and_push()
    print(f"[ROUTINE-FINISH] SCHEMA_FAIL: {len(errors)} errors")
    for e in errors[:10]:
        print(f"  - {e}")
    return 1


def _rewrite_pending_stubs(remaining: List[Dict]) -> None:
    """Atomically replace state/pending_postmortems.jsonl with the unprocessed subset."""
    path = pending_postmortems_path()
    if not remaining:
        if os.path.exists(path):
            os.remove(path)
        return
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for stub in remaining:
            f.write(json.dumps(stub, default=str) + "\n")
    os.replace(tmp, path)


def process_lessons(lessons: List[Dict] | None) -> Dict[str, Any]:
    """Apply Claude's lesson prose to pending post-mortem stubs, write rows
    to failure_log.md, and rewrite the pending file with only unprocessed
    stubs.

    Contract: a lesson only mutates state if its market_id appears in the
    currently-pending stubs. Orphan lessons (fabricated market_ids) are
    logged and discarded.
    """
    stubs = load_pending()
    stubs_by_mid = {s.get("market_id"): s for s in stubs}

    received = list(lessons or [])
    matched = 0
    orphaned = 0
    processed_mids: set = set()

    for lesson in received:
        mid = lesson.get("market_id")
        stub = stubs_by_mid.get(mid)
        if stub is None:
            orphaned += 1
            print(f"[ROUTINE-FINISH] orphan lesson for market_id={mid!r} — skipping")
            continue
        append_failure_row(
            date=lesson["date"],
            question=lesson["question"],
            predicted=lesson["predicted"],
            outcome=lesson["outcome"],
            loss=lesson["loss"],
            category=lesson["category"],
            lesson=lesson["lesson"],
        )
        matched += 1
        processed_mids.add(mid)

    remaining = [s for s in stubs if s.get("market_id") not in processed_mids]
    _rewrite_pending_stubs(remaining)

    return {
        "stubs_pending_at_start": len(stubs),
        "lessons_received": len(received),
        "lessons_matched": matched,
        "lessons_orphaned": orphaned,
        "stubs_remaining_after": len(remaining),
    }


def _load_and_validate() -> Tuple[List[Dict] | None, List[Dict] | None, List[str]]:
    """Read preds.json (required) + lessons.json (optional). Return
    (preds, lessons, errors). On any error, preds/lessons may be None."""
    errors: List[str] = []

    preds_obj = _read_json_or_none(PREDS_PATH)
    if preds_obj is None:
        errors.append(f"{PREDS_PATH}: file missing")
    elif preds_obj == "__UNPARSEABLE__":
        errors.append(f"{PREDS_PATH}: unparseable JSON")
    else:
        errors.extend(validate_predictions(preds_obj))

    lessons_obj = _read_json_or_none(LESSONS_PATH)
    if lessons_obj == "__UNPARSEABLE__":
        errors.append(f"{LESSONS_PATH}: unparseable JSON")
        lessons_obj = None
    elif lessons_obj is not None:
        errors.extend(validate_lessons(lessons_obj))

    if errors:
        return None, None, errors
    return preds_obj or [], lessons_obj, []


def _execute_predictions(preds: List[Dict], dry_run: bool = False) -> Tuple[List[Dict], Dict[str, int]]:
    if dry_run:
        results = [{"status": "DRY_RUN", "market_id": p.get("market_id")} for p in preds]
        return results, {"PLACED": 0, "BLOCKED": 0, "SKIPPED": 0}

    from execute import execute_prediction

    outcomes = {"PLACED": 0, "BLOCKED": 0, "SKIPPED": 0}
    results: List[Dict] = []
    for p in preds:
        try:
            res = execute_prediction(p)
        except Exception as e:
            res = {"status": "EXCEPTION", "market_id": p.get("market_id"), "error": str(e)}
        results.append(res)
        status = (res or {}).get("status", "")
        if status in outcomes:
            outcomes[status] += 1
    return results, outcomes


def _send_notifications(dry_run: bool = False) -> Dict[str, str]:
    # Never fire real push notifications in dry-run. NTFY_TOPIC may be set
    # in dev, so even a successful smoke test would spam the user's phone,
    # and send_daily_digest_if_due() consumes the once-per-UTC-day marker,
    # suppressing tomorrow's real digest.
    if dry_run:
        return {"summary": "skipped_dry_run", "daily": "skipped_dry_run"}
    from scripts.notify import send_summary_from_state, send_daily_digest_if_due
    summary = "sent" if send_summary_from_state() else "skipped_or_failed"
    daily = "sent" if send_daily_digest_if_due() else "already_sent_today_or_failed"
    return {"summary": summary, "daily": daily}


def _bankroll_snapshot() -> Dict[str, float]:
    try:
        import bankroll
        st = bankroll.load_state()
        br = float(st.get("bankroll", 0.0))
        exp = float(st.get("current_exposure", 0.0))
        return {"bankroll": br, "exposure_pct": (exp / br * 100) if br else 0.0}
    except Exception:
        return {"bankroll": 0.0, "exposure_pct": 0.0}


def _open_positions_count() -> int:
    try:
        import position_registry
        return len(position_registry.load_active_positions())
    except Exception:
        return 0


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="PolyBot routine finish wrapper")
    parser.add_argument("--dry-run", action="store_true",
                        help="Validate + report without executing trades or pushing")
    args, _ = parser.parse_known_args()
    dry_run: bool = args.dry_run

    run_start = _utc_iso()
    try:
        preds, lessons, errors = _load_and_validate()
        if errors:
            return _handle_schema_fail(errors, run_start, dry_run=dry_run)

        postmortem_summary = process_lessons(lessons)
        exec_results, outcomes = _execute_predictions(preds, dry_run=dry_run)
        notif_summary = _send_notifications(dry_run=dry_run)

        if not dry_run:
            _release_marker()

        bank = _bankroll_snapshot()
        report = {
            "state": "COMPLETED",
            "run_start": run_start,
            "run_finish": _utc_iso(),
            "schema_valid": True,
            "predictions_processed": len(preds),
            "postmortems": postmortem_summary,
            "outcomes": outcomes,
            "bankroll": bank["bankroll"],
            "open_positions": _open_positions_count(),
            "exposure_pct": bank["exposure_pct"],
            "notifications": notif_summary,
            "commit_allowlist_enforced": True,
        }
        if dry_run:
            report["dry_run"] = True
        _atomic_write_json(REPORT_PATH, report)

        cp = commit_and_push(dry_run=dry_run)
        report["scrub"] = cp["scrub"]
        _atomic_write_json(REPORT_PATH, report)
        print(f"[ROUTINE-FINISH] COMPLETED predictions={len(preds)} outcomes={outcomes} "
              f"pushed={cp['pushed']} retries={cp.get('retries', 0)}")
        return 0

    except Exception:
        tb = traceback.format_exc()
        traceback.print_exc()
        _notify_anomaly(f"routine_finish crashed: {tb[-500:]}")
        try:
            _release_marker()
            _atomic_write_json(REPORT_PATH, {
                "state": "CRASHED",
                "run_start": run_start,
                "run_finish": _utc_iso(),
                "error": tb,
            })
            commit_and_push(dry_run=dry_run)
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
