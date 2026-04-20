"""Tests for merge_routine_branches conflict resolvers."""
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from scripts.merge_routine_branches import resolve_append_only_jsonl


def _write_conflict(path: Path, ours: list[str], theirs: list[str], common_before: list[str] = None) -> None:
    """Write a synthetic JSONL file with a conflict block to exercise the resolver."""
    lines = []
    for ln in (common_before or []):
        lines.append(ln)
    lines.append("<<<<<<< HEAD")
    lines.extend(ours)
    lines.append("=======")
    lines.extend(theirs)
    lines.append(">>>>>>> origin/claude/wonderful-foo")
    path.write_text("\n".join(lines) + "\n")


def test_resolve_interleaves_by_logged_at(tmp_path):
    path = tmp_path / "trades.jsonl"
    common = [json.dumps({"market_id": "pre", "status": "PLACED", "logged_at": "2026-04-20T00:00:00Z"})]
    ours = [
        json.dumps({"market_id": "a1", "status": "SKIPPED", "logged_at": "2026-04-20T06:15:03Z"}),
        json.dumps({"market_id": "a2", "status": "SKIPPED", "logged_at": "2026-04-20T06:15:04Z"}),
    ]
    theirs = [
        json.dumps({"market_id": "b1", "status": "PLACED", "logged_at": "2026-04-20T12:13:40Z"}),
        json.dumps({"market_id": "b2", "status": "SKIPPED", "logged_at": "2026-04-20T12:13:41Z"}),
    ]
    _write_conflict(path, ours, theirs, common_before=common)

    resolve_append_only_jsonl(path)

    out_lines = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    assert len(out_lines) == 5
    timestamps = [r["logged_at"] for r in out_lines]
    assert timestamps == sorted(timestamps)  # chronological
    assert "a1" in [r["market_id"] for r in out_lines]
    assert "b1" in [r["market_id"] for r in out_lines]


def test_resolve_deduplicates_identical_lines(tmp_path):
    """Both branches may have appended the same row if Claude retried the
    same prediction. Exact duplicates must collapse."""
    path = tmp_path / "trades.jsonl"
    dup = json.dumps({"market_id": "x", "status": "SKIPPED", "logged_at": "2026-04-20T06:15:03Z"})
    _write_conflict(path, [dup], [dup])

    resolve_append_only_jsonl(path)

    out = [l for l in path.read_text().splitlines() if l.strip()]
    assert len(out) == 1


def test_resolve_handles_multiple_conflict_blocks(tmp_path):
    path = tmp_path / "trades.jsonl"
    text_lines = [
        json.dumps({"market_id": "pre", "logged_at": "2026-04-19T00:00:00Z"}),
        "<<<<<<< HEAD",
        json.dumps({"market_id": "a", "logged_at": "2026-04-20T06:00:00Z"}),
        "=======",
        json.dumps({"market_id": "b", "logged_at": "2026-04-20T12:00:00Z"}),
        ">>>>>>> origin/branch",
        json.dumps({"market_id": "mid", "logged_at": "2026-04-20T18:00:00Z"}),
        "<<<<<<< HEAD",
        json.dumps({"market_id": "c", "logged_at": "2026-04-21T06:00:00Z"}),
        "=======",
        json.dumps({"market_id": "d", "logged_at": "2026-04-21T12:00:00Z"}),
        ">>>>>>> origin/branch",
    ]
    path.write_text("\n".join(text_lines) + "\n")

    resolve_append_only_jsonl(path)

    out = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    assert [r["market_id"] for r in out] == ["pre", "a", "b", "mid", "c", "d"]


def test_resolve_validates_json_after(tmp_path):
    """The resolver's last step should validate all emitted lines are JSON."""
    import pytest
    path = tmp_path / "trades.jsonl"
    bad = '{"market_id": "broken", "logged_at": '  # malformed
    _write_conflict(path, [bad], [json.dumps({"market_id": "ok", "logged_at": "2026-04-20T06:00:00Z"})])

    with pytest.raises(json.JSONDecodeError):
        resolve_append_only_jsonl(path)
