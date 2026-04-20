"""
Merge cloud-routine feature branches back into master.

Context: Claude Routines has a platform-level "Allow unrestricted git push"
permission. When it's disabled (the default for untrusted repos), the cloud
routine can't push to master, so it silently diverts state commits onto a
disposable `claude/wonderful-*` feature branch. The local dashboard reads
master, so without a merge step, the dashboard never sees new runs and
local state drifts.

This script fetches origin, finds every `origin/claude/wonderful-*` branch
that isn't already merged into master, merges them chronologically with
automatic resolution for the known-safe conflict patterns (append-only
JSONL, regenerable performance.md, last-writer-wins on snapshot JSON),
regenerates performance.md from the merged data, pushes master, and
optionally deletes the merged feature branches from origin.

Idempotent — no-op when there's nothing to merge.

Usage:
    python scripts/merge_routine_branches.py [--dry-run] [--no-push] [--keep-branches]
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BRANCH_GLOB = "claude/wonderful-"
APPEND_ONLY_JSONL = {
    "state/2026-04/trades.jsonl",
    "state/2026-04/predictions.jsonl",
}
REGENERABLE = {"state/performance.md"}


def run(cmd: list[str], check: bool = True, capture: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=REPO_ROOT, check=check,
        capture_output=capture, text=True,
    )


def feature_branches_to_merge() -> list[tuple[str, str]]:
    """Return [(branch_name, commit_date_iso)] for unmerged feature branches."""
    run(["git", "fetch", "origin", "--prune"])
    remote = run(
        ["git", "for-each-ref",
         "--format=%(refname:short)\t%(committerdate:iso-strict)",
         "refs/remotes/origin/"]
    ).stdout.splitlines()
    candidates = []
    for line in remote:
        if not line.strip():
            continue
        name, date = line.split("\t")
        if BRANCH_GLOB not in name:
            continue
        # Skip if already merged into master
        merged = run(
            ["git", "merge-base", "--is-ancestor", name, "master"],
            check=False,
        )
        if merged.returncode == 0:
            continue
        candidates.append((name, date))
    candidates.sort(key=lambda t: t[1])
    return candidates


def resolve_append_only_jsonl(path: Path) -> None:
    """Keep lines from both sides, chronologically by logged_at."""
    text = path.read_text()
    sections_a, sections_b = [], []
    in_a, in_b = False, False
    clean = []
    for line in text.splitlines():
        if line.startswith("<<<<<<<"):
            in_a, in_b = True, False
            continue
        if line.startswith("======="):
            in_a, in_b = False, True
            continue
        if line.startswith(">>>>>>>"):
            combined = sorted(
                sections_a + sections_b,
                key=lambda l: l.split('"logged_at":', 1)[1] if '"logged_at":' in l else l,
            )
            # Deduplicate exact lines
            seen = set()
            for c in combined:
                if c not in seen:
                    clean.append(c)
                    seen.add(c)
            sections_a, sections_b = [], []
            in_a = in_b = False
            continue
        if in_a:
            sections_a.append(line)
        elif in_b:
            sections_b.append(line)
        else:
            clean.append(line)
    path.write_text("\n".join(clean) + "\n")
    # Validate
    for i, ln in enumerate(path.read_text().splitlines(), 1):
        if ln.strip():
            json.loads(ln)  # raises if malformed


def resolve_theirs(path: Path) -> None:
    run(["git", "checkout", "--theirs", str(path.relative_to(REPO_ROOT))])


def resolve_conflicts() -> list[str]:
    """Resolve every conflicted path per file-type rules. Returns list of
    unresolvable paths that need human review."""
    status = run(["git", "diff", "--name-only", "--diff-filter=U"]).stdout.splitlines()
    unresolved = []
    for p in status:
        full = REPO_ROOT / p
        if p in APPEND_ONLY_JSONL:
            print(f"  resolving {p} (chronological interleave)")
            resolve_append_only_jsonl(full)
            run(["git", "add", p])
        elif p in REGENERABLE:
            print(f"  resolving {p} (will regenerate after merge)")
            resolve_theirs(full)
            run(["git", "add", p])
        elif p.endswith(".json"):
            # Snapshot JSON (bankroll, active_positions, do_not_trade):
            # take the later branch's version (last-writer-wins). For
            # active_positions.json this is only safe when prior runs had
            # zero PLACED trades; we still flag it for human awareness.
            print(f"  resolving {p} (last-writer-wins; REVIEW if prior run placed trades)")
            resolve_theirs(full)
            run(["git", "add", p])
        else:
            unresolved.append(p)
    return unresolved


def regenerate_performance_md() -> None:
    sys.path.insert(0, str(REPO_ROOT))
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    from scripts.calibration import compute_metrics, write_performance_md
    write_performance_md(compute_metrics())
    if run(["git", "diff", "--quiet", "state/performance.md"], check=False).returncode != 0:
        run(["git", "add", "state/performance.md"])


def merge_one(branch: str) -> bool:
    print(f"\nMerging {branch} ...")
    msg = f"merge: {branch.removeprefix('origin/')} state into master"
    result = run(
        ["git", "merge", "--no-ff", "-m", msg, branch],
        check=False,
    )
    if result.returncode == 0:
        print(f"  clean merge")
        return True
    print(f"  conflicts — auto-resolving")
    unresolved = resolve_conflicts()
    if unresolved:
        print(f"  ERROR: unresolved paths need human review: {unresolved}")
        run(["git", "merge", "--abort"], check=False)
        return False
    # Complete the merge. --no-edit keeps the auto-generated merge message.
    run(["git", "commit", "--no-edit"])
    return True


def delete_remote_branches(branches: list[str]) -> None:
    for b in branches:
        short = b.removeprefix("origin/")
        print(f"  deleting origin/{short}")
        run(["git", "push", "origin", "--delete", short], check=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true",
                        help="List branches that would be merged, do not modify anything.")
    parser.add_argument("--no-push", action="store_true",
                        help="Merge locally but do not push to origin.")
    parser.add_argument("--keep-branches", action="store_true",
                        help="Do not delete feature branches from origin after merging.")
    args = parser.parse_args()

    # Safety: refuse to run with uncommitted tracked changes (untracked is fine).
    dirty = run(["git", "status", "--porcelain", "--untracked-files=no"]).stdout.strip()
    if dirty:
        print("ERROR: working tree has uncommitted changes. Commit or stash first.")
        print(dirty)
        sys.exit(2)

    # Safety: must be on master.
    current = run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    if current != "master":
        print(f"ERROR: must run from master (currently on {current})")
        sys.exit(2)

    to_merge = feature_branches_to_merge()
    if not to_merge:
        print("Nothing to merge. Master is up to date.")
        return

    print(f"Found {len(to_merge)} unmerged routine branch(es):")
    for name, date in to_merge:
        print(f"  {date[:19]}  {name}")

    if args.dry_run:
        return

    # Pull master first so we merge onto the freshest base.
    run(["git", "pull", "--ff-only", "origin", "master"])

    for branch, _ in to_merge:
        if not merge_one(branch):
            print(f"\nABORTING at {branch}. Resolve manually and rerun.")
            sys.exit(1)

    regenerate_performance_md()
    if run(["git", "diff", "--cached", "--quiet"], check=False).returncode != 0:
        run(["git", "commit", "-m", "chore: regenerate performance.md after routine merges"])

    if args.no_push:
        print("\nLocal merges complete. --no-push specified; not pushing.")
        return

    run(["git", "push", "origin", "master"])
    print("\nPushed merged master to origin.")

    if not args.keep_branches:
        print("\nDeleting merged feature branches from origin:")
        delete_remote_branches([b for b, _ in to_merge])

    print("\nDone.")


if __name__ == "__main__":
    main()
