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
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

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


def scrub_working_tree(allowlist: List[str]) -> Dict[str, Any]:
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
    """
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


def commit_and_push() -> Dict[str, Any]:
    """Scrub disallowed changes, stage the allowlist, commit if non-empty,
    push with one rebase-retry on rejection.

    Returns {"committed": bool, "pushed": bool, "retries": int, "scrub": {...}}.
    """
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

    # Push with rebase-retry
    push = _run_git("push", "origin", "master", check=False)
    retries = 0
    if push.returncode != 0:
        _run_git("pull", "--rebase", "origin", "master", check=False)
        push = _run_git("push", "origin", "master", check=False)
        retries = 1

    return {
        "committed": True,
        "pushed": push.returncode == 0,
        "retries": retries,
        "scrub": scrub_summary,
    }
