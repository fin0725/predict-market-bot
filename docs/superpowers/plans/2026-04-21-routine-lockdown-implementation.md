# Routine Lockdown — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the 289-line Claude-driven cloud prompt with two deterministic Python wrappers (`routine_start.py`, `routine_finish.py`) so Claude-in-cloud only produces prediction + post-mortem JSON and never touches state.

**Architecture:** Claude reads data from `state/run/*.json`, writes predictions/lessons back to `state/run/*.json`. All lifecycle (lock, scan, execute, resolve, notify, commit, push, scrub) is Python. Schema-validated IO. Atomic commit+push on every terminal path (including SCHEMA_FAIL) to prevent marker deadlock.

**Tech Stack:** Python 3.11+, pytest, freezegun, existing repo modules (`execute`, `resolve`, `scanner`, `position_registry`, `bankroll`, `do_not_trade`, `scripts/calibration`, `scripts/process_pending_actions`, `scripts/postmortem_writer`, `scripts/notify`, `clients/*`).

**Spec:** `docs/superpowers/specs/2026-04-21-routine-lockdown.md`

---

## File Structure

### New files

| Path | Responsibility | ~LOC |
|---|---|---|
| `scripts/routine_schemas.py` | Schema validators for Claude's JSON outputs | 110 |
| `scripts/routine_start.py` | Run setup: wipe state/run, lock, resolve, pending, scan | 220 |
| `scripts/routine_finish.py` | Run completion: validate, postmortems, execute, notify, commit, push, unlock | 280 |
| `tests/test_routine_schemas.py` | Validator unit tests | 200 |
| `tests/test_routine_start.py` | Integration tests for start wrapper | 400 |
| `tests/test_routine_finish.py` | Integration tests for finish wrapper | 700 |
| `state/run/.gitkeep` | Keep directory in git | 0 |

### Modified files

| Path | Change |
|---|---|
| `.claude/skills/polybot-run/CLOUD_PROMPT.md` | Rewrite to ~40 lines, 3 steps |
| `.claude/skills/polybot-run/SKILL.md` | Rewrite to mirror CLOUD_PROMPT.md |
| `CLAUDE.md` | Append "2026-04-21 — routine lockdown" section |
| `.gitignore` | (verify `state/run/` is NOT ignored — all state/run artifacts must commit) |

### Not touched

All other files. `execute.py`, `resolve.py`, `scanner.py`, `validate_risk.py`, `position_registry.py`, `bankroll.py`, `do_not_trade.py`, `clients/*`, `dashboard/*`, `scripts/calibration.py`, `scripts/notify.py`, `scripts/process_pending_actions.py`, `scripts/postmortem_writer.py`, and every existing test.

---

## Phase 1 — Schema validators

Foundation: pure-function validators with no side effects. Built first because both wrappers depend on them.

### Task 1: `routine_schemas.py` — validate_predictions happy path

**Files:**
- Create: `scripts/routine_schemas.py`
- Test: `tests/test_routine_schemas.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_routine_schemas.py
"""Validators for the JSON contracts between Claude and routine_finish.py.

The fundamental guarantee these tests protect: garbage in → hard reject
before any side-effect (no partial execute.py, no half-written failure_log).
"""
import pytest

from scripts.routine_schemas import validate_predictions, validate_lessons


def _valid_pred():
    return {
        "market_id": "mkt_001",
        "question": "Will X happen?",
        "p_model": 0.67,
        "p_market": 0.49,
        "edge": 0.18,
        "side": "YES",
        "confidence": "HIGH",
        "reasoning": {
            "base_rate": "base",
            "key_evidence_for": ["a"],
            "key_evidence_against": [],
            "crowd_signal": "crowd",
            "bias_check": "bias",
            "final_reasoning": "tl;dr",
        },
        "sources_used": 12,
        "skip_trade": False,
        "skip_reason": None,
    }


def test_validate_predictions_accepts_valid_array():
    errors = validate_predictions([_valid_pred()])
    assert errors == []


def test_validate_predictions_accepts_empty_array():
    assert validate_predictions([]) == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_routine_schemas.py::test_validate_predictions_accepts_valid_array -v`
Expected: FAIL with `ModuleNotFoundError: scripts.routine_schemas`.

- [ ] **Step 3: Write minimal implementation**

```python
# scripts/routine_schemas.py
"""JSON-schema validators for the contract between Claude-in-cloud and
routine_finish.py. Errors are returned as a list of strings — empty list
means valid. Philosophy: reject missing/wrong-typed required fields, allow
unknown extras (forward compatibility)."""
from __future__ import annotations

from typing import Any, List

_PRED_REQUIRED_FIELDS = {
    "market_id": str,
    "question": str,
    "p_model": float,
    "p_market": float,
    "edge": float,
    "side": str,
    "confidence": str,
    "reasoning": dict,
    "sources_used": int,
    "skip_trade": bool,
}

_REASONING_REQUIRED = {"base_rate", "key_evidence_for", "key_evidence_against",
                       "crowd_signal", "bias_check", "final_reasoning"}

_VALID_SIDES = {"YES", "NO"}
_VALID_CONFIDENCE = {"VERY_LOW", "LOW", "MEDIUM", "HIGH"}


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def validate_predictions(obj: Any) -> List[str]:
    """Validate an array of prediction objects. Returns list of error strings."""
    errors: List[str] = []
    if not isinstance(obj, list):
        return [f"predictions root: expected list, got {type(obj).__name__}"]
    for i, pred in enumerate(obj):
        if not isinstance(pred, dict):
            errors.append(f"preds[{i}]: expected object, got {type(pred).__name__}")
            continue
        errors.extend(_validate_pred(pred, i))
    return errors


def _validate_pred(pred: dict, i: int) -> List[str]:
    out: List[str] = []
    for field, typ in _PRED_REQUIRED_FIELDS.items():
        if field not in pred:
            out.append(f"preds[{i}]: missing required field '{field}'")
            continue
        val = pred[field]
        if typ is float and _is_number(val):
            continue
        if not isinstance(val, typ):
            out.append(f"preds[{i}].{field}: expected {typ.__name__}, got {type(val).__name__}")
    return out


def validate_lessons(obj: Any) -> List[str]:
    """Placeholder — filled in by later task."""
    return []
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_routine_schemas.py -v`
Expected: both tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_schemas.py tests/test_routine_schemas.py
git commit -m "feat(routine): add routine_schemas.validate_predictions happy path"
```

---

### Task 2: validate_predictions — field-level errors

**Files:**
- Modify: `scripts/routine_schemas.py`
- Test: `tests/test_routine_schemas.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_routine_schemas.py`:

```python
def test_missing_required_field_is_reported():
    p = _valid_pred()
    del p["p_model"]
    errors = validate_predictions([p])
    assert any("p_model" in e for e in errors)


def test_wrong_type_reports_field():
    p = _valid_pred()
    p["p_model"] = "high"
    errors = validate_predictions([p])
    assert any("p_model" in e for e in errors)


def test_p_model_out_of_range_rejected():
    p = _valid_pred()
    p["p_model"] = 1.05
    errors = validate_predictions([p])
    assert any("p_model" in e and "range" in e.lower() for e in errors)


def test_p_model_at_zero_rejected():
    p = _valid_pred()
    p["p_model"] = 0.0
    assert any("p_model" in e for e in validate_predictions([p]))


def test_invalid_side_rejected():
    p = _valid_pred()
    p["side"] = "MAYBE"
    assert any("side" in e for e in validate_predictions([p]))


def test_invalid_confidence_rejected():
    p = _valid_pred()
    p["confidence"] = "KINDA"
    assert any("confidence" in e for e in validate_predictions([p]))


def test_reasoning_missing_subfield_rejected():
    p = _valid_pred()
    del p["reasoning"]["crowd_signal"]
    assert any("crowd_signal" in e for e in validate_predictions([p]))


def test_skip_trade_true_requires_skip_reason():
    p = _valid_pred()
    p["skip_trade"] = True
    p["skip_reason"] = None
    assert any("skip_reason" in e for e in validate_predictions([p]))


def test_skip_trade_true_with_reason_ok():
    p = _valid_pred()
    p["skip_trade"] = True
    p["skip_reason"] = "Only 4 sources"
    assert validate_predictions([p]) == []


def test_extra_unknown_keys_allowed():
    p = _valid_pred()
    p["future_claude_field"] = "something"
    assert validate_predictions([p]) == []


def test_non_list_root_rejected():
    assert validate_predictions({"not": "a list"})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_schemas.py -v`
Expected: ~9 FAILs (range check, side enum, confidence enum, reasoning subfields, skip_reason rule not yet implemented).

- [ ] **Step 3: Extend the validator**

Replace `_validate_pred` and add helpers in `scripts/routine_schemas.py`:

```python
def _validate_pred(pred: dict, i: int) -> List[str]:
    out: List[str] = []
    for field, typ in _PRED_REQUIRED_FIELDS.items():
        if field not in pred:
            out.append(f"preds[{i}]: missing required field '{field}'")
            continue
        val = pred[field]
        if typ is float:
            if not _is_number(val):
                out.append(f"preds[{i}].{field}: expected number, got {type(val).__name__}")
            continue
        if not isinstance(val, typ):
            out.append(f"preds[{i}].{field}: expected {typ.__name__}, got {type(val).__name__}")

    # Range + enum checks run only if the required field was present
    if _is_number(pred.get("p_model")):
        pm = pred["p_model"]
        if not (0.01 <= pm <= 0.99):
            out.append(f"preds[{i}].p_model={pm} out of range [0.01, 0.99]")
    if _is_number(pred.get("p_market")):
        pk = pred["p_market"]
        if not (0.0 <= pk <= 1.0):
            out.append(f"preds[{i}].p_market={pk} out of range [0.0, 1.0]")
    if isinstance(pred.get("side"), str) and pred["side"] not in _VALID_SIDES:
        out.append(f"preds[{i}].side={pred['side']!r} must be one of {sorted(_VALID_SIDES)}")
    if isinstance(pred.get("confidence"), str) and pred["confidence"] not in _VALID_CONFIDENCE:
        out.append(f"preds[{i}].confidence={pred['confidence']!r} must be one of {sorted(_VALID_CONFIDENCE)}")
    if isinstance(pred.get("reasoning"), dict):
        missing = _REASONING_REQUIRED - set(pred["reasoning"].keys())
        for m in sorted(missing):
            out.append(f"preds[{i}].reasoning: missing required subfield '{m}'")
    # skip_reason conditional requirement
    if pred.get("skip_trade") is True:
        sr = pred.get("skip_reason")
        if not isinstance(sr, str) or not sr.strip():
            out.append(f"preds[{i}]: skip_trade=true requires non-empty skip_reason")
    return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_routine_schemas.py -v`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_schemas.py tests/test_routine_schemas.py
git commit -m "feat(routine): enforce field-level prediction schema with enums and ranges"
```

---

### Task 3: validate_lessons

**Files:**
- Modify: `scripts/routine_schemas.py`
- Test: `tests/test_routine_schemas.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_routine_schemas.py`:

```python
def _valid_lesson():
    return {
        "market_id": "mkt_001",
        "date": "2026-04-21",
        "question": "Will X happen?",
        "predicted": 0.70,
        "outcome": 0,
        "loss": 5.0,
        "category": "overconfidence",
        "lesson": "We weighted Reddit too heavily.",
    }


def test_validate_lessons_accepts_valid():
    assert validate_lessons([_valid_lesson()]) == []


def test_validate_lessons_accepts_empty():
    assert validate_lessons([]) == []


def test_lesson_missing_field_rejected():
    ls = _valid_lesson()
    del ls["lesson"]
    assert any("lesson" in e for e in validate_lessons([ls]))


def test_lesson_outcome_out_of_range_rejected():
    ls = _valid_lesson()
    ls["outcome"] = 2
    assert any("outcome" in e for e in validate_lessons([ls]))


def test_lesson_wrong_type_rejected():
    ls = _valid_lesson()
    ls["predicted"] = "high"
    assert any("predicted" in e for e in validate_lessons([ls]))


def test_lessons_non_list_rejected():
    assert validate_lessons({"foo": "bar"})
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_schemas.py -v -k lesson`
Expected: 4 FAILs (stub returns []).

- [ ] **Step 3: Implement validate_lessons**

Replace the stub in `scripts/routine_schemas.py`:

```python
_LESSON_REQUIRED_FIELDS = {
    "market_id": str,
    "date": str,
    "question": str,
    "predicted": float,
    "outcome": int,
    "loss": float,
    "category": str,
    "lesson": str,
}


def validate_lessons(obj: Any) -> List[str]:
    errors: List[str] = []
    if not isinstance(obj, list):
        return [f"lessons root: expected list, got {type(obj).__name__}"]
    for i, lesson in enumerate(obj):
        if not isinstance(lesson, dict):
            errors.append(f"lessons[{i}]: expected object, got {type(lesson).__name__}")
            continue
        errors.extend(_validate_lesson(lesson, i))
    return errors


def _validate_lesson(lesson: dict, i: int) -> List[str]:
    out: List[str] = []
    for field, typ in _LESSON_REQUIRED_FIELDS.items():
        if field not in lesson:
            out.append(f"lessons[{i}]: missing required field '{field}'")
            continue
        val = lesson[field]
        if typ is float:
            if not _is_number(val):
                out.append(f"lessons[{i}].{field}: expected number, got {type(val).__name__}")
            continue
        if typ is int and isinstance(val, bool):
            out.append(f"lessons[{i}].{field}: expected int, got bool")
            continue
        if not isinstance(val, typ):
            out.append(f"lessons[{i}].{field}: expected {typ.__name__}, got {type(val).__name__}")
    if isinstance(lesson.get("outcome"), int) and not isinstance(lesson["outcome"], bool):
        if lesson["outcome"] not in (0, 1):
            out.append(f"lessons[{i}].outcome={lesson['outcome']} must be 0 or 1")
    return out
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_routine_schemas.py -v`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_schemas.py tests/test_routine_schemas.py
git commit -m "feat(routine): add validate_lessons for post-mortem JSON contract"
```

---

## Phase 2 — routine_start.py

Setup wrapper: writes `state/run/status.json` + `state/run/markets.json` + `state/run/pending_postmortems.json`. Claude reads these in step 2 of the cloud prompt.

### Task 4: `routine_start.py` — wipe state/run/ + INITIALIZING status

**Files:**
- Create: `scripts/routine_start.py`
- Test: `tests/test_routine_start.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_routine_start.py`:

```python
"""Tests for routine_start.py — the run-setup wrapper.

The first-action guarantee: when the script starts, state/run/ is wiped
clean and status.json = INITIALIZING, so no stale READY file from a prior
run can be mistaken as the current one.
"""
import json
import os
from pathlib import Path

import pytest

from scripts import routine_start as rs


def _read_status():
    with open("state/run/status.json") as f:
        return json.load(f)


def test_first_action_wipes_state_run_and_writes_initializing(tmp_logs, monkeypatch):
    """Pre-seed a stale READY status from a previous run, verify it's gone
    the moment wipe_and_init() runs."""
    os.makedirs("state/run", exist_ok=True)
    with open("state/run/status.json", "w") as f:
        json.dump({"state": "READY", "markets_count": 99}, f)
    with open("state/run/markets.json", "w") as f:
        json.dump([{"stale": True}], f)

    rs.wipe_and_init_run_dir()

    status = _read_status()
    assert status["state"] == "INITIALIZING"
    assert "run_start" in status
    assert not os.path.exists("state/run/markets.json")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_routine_start.py::test_first_action_wipes_state_run_and_writes_initializing -v`
Expected: FAIL (`scripts.routine_start` missing).

- [ ] **Step 3: Write minimal implementation**

Create `scripts/routine_start.py`:

```python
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


def main() -> int:
    try:
        wipe_and_init_run_dir()
    except Exception:
        # If we can't even wipe state/run/, the script crashes hard.
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_routine_start.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_start.py tests/test_routine_start.py
git commit -m "feat(routine): routine_start wipe_and_init_run_dir first action"
```

---

### Task 5: Kill switch handling (STOP file + POLYBOT_DISABLED env var)

**Files:**
- Modify: `scripts/routine_start.py`
- Test: `tests/test_routine_start.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_routine_start.py`:

```python
def test_stop_file_triggers_disabled(tmp_logs, monkeypatch):
    Path("STOP").touch()
    # Avoid running the network-touching steps
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "DISABLED"
    assert "STOP" in status["reason"]


def test_polybot_disabled_env_triggers_disabled(tmp_logs, monkeypatch):
    monkeypatch.setenv("POLYBOT_DISABLED", "1")
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "DISABLED"
    assert "POLYBOT_DISABLED" in status["reason"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_start.py -v -k "stop_file or polybot_disabled"`
Expected: FAIL (status still INITIALIZING, no kill-switch logic yet).

- [ ] **Step 3: Extend main()**

Replace the `main()` in `scripts/routine_start.py`:

```python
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

        return 0
    except Exception:
        traceback.print_exc()
        try:
            write_status("FAILED", reason=traceback.format_exc(limit=5))
        except Exception:
            pass
        return 1
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_routine_start.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_start.py tests/test_routine_start.py
git commit -m "feat(routine): kill-switch handling writes DISABLED status"
```

---

### Task 6: Env check — MANIFOLD_API_KEY required

**Files:**
- Modify: `scripts/routine_start.py`
- Test: `tests/test_routine_start.py`

- [ ] **Step 1: Write failing test**

```python
def test_missing_manifold_api_key_triggers_failed(tmp_logs, monkeypatch):
    monkeypatch.delenv("MANIFOLD_API_KEY", raising=False)
    # Ensure kill switch is not tripped so env check is reached
    monkeypatch.delenv("POLYBOT_DISABLED", raising=False)

    rc = rs.main()
    assert rc == 1

    status = _read_status()
    assert status["state"] == "FAILED"
    assert "MANIFOLD_API_KEY" in status["reason"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_routine_start.py::test_missing_manifold_api_key_triggers_failed -v`
Expected: FAIL.

- [ ] **Step 3: Add env check**

In `scripts/routine_start.py`, after the kill-switch block in `main()`:

```python
        if not os.environ.get("MANIFOLD_API_KEY"):
            write_status("FAILED", reason="MANIFOLD_API_KEY missing")
            print("[ROUTINE-START] FAILED: MANIFOLD_API_KEY missing")
            return 1
```

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_routine_start.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_start.py tests/test_routine_start.py
git commit -m "feat(routine): enforce MANIFOLD_API_KEY presence in start"
```

---

### Task 7: Concurrency lock with HEAD~1 reset on race loss

**Files:**
- Modify: `scripts/routine_start.py`
- Test: `tests/test_routine_start.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_routine_start.py`:

```python
import subprocess


def _init_git_repo(path, remote_path=None):
    """Initialize a repo with one initial commit, optional bare remote."""
    subprocess.run(["git", "init", "-b", "master"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=path, check=True)
    (path / "README.md").write_text("x")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, capture_output=True)
    if remote_path:
        subprocess.run(["git", "init", "--bare", "-b", "master"], cwd=remote_path, check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=path, check=True)
        subprocess.run(["git", "push", "-u", "origin", "master"], cwd=path, check=True, capture_output=True)


def test_lock_race_loss_discards_only_marker_commit(tmp_path, monkeypatch):
    """On push rejection, reset exactly one commit (the marker). Developer's
    unpushed commits must survive."""
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.delenv("POLYBOT_DISABLED", raising=False)

    # Seed two unpushed developer commits
    (work / "dev1.txt").write_text("a")
    subprocess.run(["git", "add", "dev1.txt"], cwd=work, check=True)
    subprocess.run(["git", "commit", "-m", "dev1"], cwd=work, check=True, capture_output=True)
    (work / "dev2.txt").write_text("b")
    subprocess.run(["git", "add", "dev2.txt"], cwd=work, check=True)
    subprocess.run(["git", "commit", "-m", "dev2"], cwd=work, check=True, capture_output=True)

    sha_before = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True
    ).stdout.strip()

    # Force push rejection by having another client push first
    rival = tmp_path / "rival"
    rival.mkdir()
    subprocess.run(["git", "clone", str(remote), str(rival)], check=True, capture_output=True)
    (rival / "rival.txt").write_text("r")
    subprocess.run(["git", "add", "rival.txt"], cwd=rival, check=True)
    subprocess.run(["git", "-c", "user.email=r@r", "-c", "user.name=r",
                    "commit", "-m", "rival"], cwd=rival, check=True, capture_output=True)
    subprocess.run(["git", "push", "origin", "master"], cwd=rival, check=True, capture_output=True)

    # Now call acquire_lock — push will be rejected, script must reset HEAD~1
    result = rs.acquire_lock()
    assert result["acquired"] is False
    assert result["reason"].startswith("lock race lost")

    sha_after = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=work, capture_output=True, text=True
    ).stdout.strip()
    assert sha_after == sha_before, "dev commits were dropped by reset"

    # Neither dev file was lost
    assert (work / "dev1.txt").exists()
    assert (work / "dev2.txt").exists()


def test_stale_marker_over_2h_is_taken_over(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    # Seed a marker 3h old
    os.makedirs("state", exist_ok=True)
    marker = Path("state/run_in_progress.marker")
    marker.write_text("stale")
    import time
    old = time.time() - (3 * 3600)
    os.utime(marker, (old, old))

    result = rs.acquire_lock()
    assert result["acquired"] is True


def test_fresh_marker_under_2h_blocks(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    os.makedirs("state", exist_ok=True)
    Path("state/run_in_progress.marker").write_text("fresh")

    result = rs.acquire_lock()
    assert result["acquired"] is False
    assert "another run active" in result["reason"].lower()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_start.py -v -k lock`
Expected: FAIL (`acquire_lock` does not exist).

- [ ] **Step 3: Add lock acquisition**

Add to `scripts/routine_start.py`:

```python
import subprocess

MARKER_PATH = "state/run_in_progress.marker"
MARKER_TTL_SECONDS = 2 * 3600


def _run_git(*args, check: bool = True, cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], check=check, capture_output=True, text=True, cwd=cwd
    )


def _marker_age_seconds(path: str) -> float | None:
    try:
        return datetime.now(timezone.utc).timestamp() - os.path.getmtime(path)
    except OSError:
        return None


def acquire_lock() -> Dict[str, Any]:
    """Attempt to acquire the git-committed run marker.

    Returns {"acquired": True} on success.
    On race loss or fresh-marker block returns
    {"acquired": False, "reason": "..."} and leaves local branch = origin/master
    (via HEAD~1 reset if we pushed a marker commit that got rejected)."""
    # 1. Pull-rebase so we see the latest marker + any concurrent commits
    _run_git("pull", "--rebase", "origin", "master", check=False)

    age = _marker_age_seconds(MARKER_PATH)
    if age is not None and age < MARKER_TTL_SECONDS:
        return {
            "acquired": False,
            "reason": f"another run active (marker {int(age)}s old, < {MARKER_TTL_SECONDS}s TTL)",
        }

    # 2. Write fresh marker and commit it
    os.makedirs("state", exist_ok=True)
    with open(MARKER_PATH, "w", encoding="utf-8") as f:
        f.write(_utc_iso() + "\n")
    _run_git("add", MARKER_PATH)
    _run_git("commit", "-m", f"lock: run starting {_utc_iso()}")

    # 3. Push — success takes the lock; rejection = race lost
    push = _run_git("push", "origin", "master", check=False)
    if push.returncode != 0:
        # Surgical undo: drop exactly the marker commit we just made.
        # DO NOT use "reset --hard origin/master" — on laptop invocations the
        # developer may have unpushed legitimate commits before ours.
        _run_git("reset", "--hard", "HEAD~1")
        return {"acquired": False, "reason": "lock race lost (push rejected)"}

    return {"acquired": True}
```

Also ensure `import subprocess` is at the top of the file (only once).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_routine_start.py -v -k lock`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_start.py tests/test_routine_start.py
git commit -m "feat(routine): concurrency lock with surgical HEAD~1 reset on race loss"
```

---

### Task 8: Wire lock into main() + configure git identity

**Files:**
- Modify: `scripts/routine_start.py`
- Test: `tests/test_routine_start.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_routine_start.py`:

```python
def test_full_main_happy_path_writes_ready(tmp_path, monkeypatch):
    """Full main() with happy lock path. Mocks out resolve/process/scanner —
    tested separately — so we can isolate the lock+status flow here."""
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    monkeypatch.delenv("POLYBOT_DISABLED", raising=False)

    # Stub out the downstream pipeline
    monkeypatch.setattr(rs, "_run_resolve", lambda: {"newly_resolved": 0, "still_open": 0, "skipped": 0})
    monkeypatch.setattr(rs, "_run_pending_actions", lambda: {"processed": 0, "skipped": 0})
    monkeypatch.setattr(rs, "_run_scan", lambda: [])
    monkeypatch.setattr(rs, "_load_postmortems", lambda: [])

    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "READY"
    assert status["markets_count"] == 0
    assert status["postmortems_count"] == 0


def test_main_race_loss_writes_disabled(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    # Race-loss injection: pre-push a rival commit so our lock push will reject
    rival = tmp_path / "rival"
    rival.mkdir()
    subprocess.run(["git", "clone", str(remote), str(rival)], check=True, capture_output=True)
    (rival / "rival.txt").write_text("r")
    subprocess.run(["git", "add", "rival.txt"], cwd=rival, check=True)
    subprocess.run(["git", "-c", "user.email=r@r", "-c", "user.name=r",
                    "commit", "-m", "rival"], cwd=rival, check=True, capture_output=True)
    subprocess.run(["git", "push", "origin", "master"], cwd=rival, check=True, capture_output=True)

    # Ensure these would blow up if called (they must not be reached after lock loss)
    def boom():
        raise AssertionError("scanner called after lock loss")
    monkeypatch.setattr(rs, "_run_scan", boom)

    rc = rs.main()
    assert rc == 0

    status = _read_status()
    assert status["state"] == "DISABLED"
    assert "lock race lost" in status["reason"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_start.py -v -k "full_main or race_loss_writes"`
Expected: FAIL.

- [ ] **Step 3: Expand main() and add stub pipeline hooks**

Replace `main()` in `scripts/routine_start.py`:

```python
def _configure_git_identity() -> None:
    _run_git("config", "user.email", "polybot@noreply.local", check=False)
    _run_git("config", "user.name", "PolyBot Routine", check=False)


def _run_resolve() -> Dict[str, Any]:
    from resolve import run_resolve
    return run_resolve()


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

        lock = acquire_lock()
        if not lock["acquired"]:
            write_status("DISABLED", reason=lock["reason"])
            print(f"[ROUTINE-START] DISABLED: {lock['reason']}")
            return 0

        resolve_summary = _run_resolve()
        pending_summary = _run_pending_actions()
        markets = _run_scan()
        postmortems = _load_postmortems()

        _atomic_write_json("state/run/markets.json", markets)
        _atomic_write_json("state/run/pending_postmortems.json", postmortems)

        write_status(
            "READY",
            markets_count=len(markets),
            postmortems_count=len(postmortems),
            resolve_summary=resolve_summary,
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_routine_start.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_start.py tests/test_routine_start.py
git commit -m "feat(routine): wire start main with lock + resolve + pending + scan"
```

---

### Task 9: Error path — resolve exception becomes FAILED status

**Files:**
- Modify: `scripts/routine_start.py` (no change needed — exceptions are caught)
- Test: `tests/test_routine_start.py`

- [ ] **Step 1: Write failing test**

```python
def test_resolve_exception_sets_failed_status(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    def boom():
        raise RuntimeError("manifold 503 in resolve")
    monkeypatch.setattr(rs, "_run_resolve", boom)
    monkeypatch.setattr(rs, "_run_pending_actions", lambda: {})
    monkeypatch.setattr(rs, "_run_scan", lambda: [])
    monkeypatch.setattr(rs, "_load_postmortems", lambda: [])

    rc = rs.main()
    assert rc == 1

    status = _read_status()
    assert status["state"] == "FAILED"
    assert "manifold 503" in status["reason"]


def test_scanner_empty_result_ok(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")

    monkeypatch.setattr(rs, "_run_resolve", lambda: {})
    monkeypatch.setattr(rs, "_run_pending_actions", lambda: {})
    monkeypatch.setattr(rs, "_run_scan", lambda: [])
    monkeypatch.setattr(rs, "_load_postmortems", lambda: [])

    rc = rs.main()
    assert rc == 0
    assert _read_status()["markets_count"] == 0
```

- [ ] **Step 2: Run tests — expect PASS already**

Run: `pytest tests/test_routine_start.py -v -k "resolve_exception or scanner_empty"`
Expected: both PASS (error handling was already in place in Task 8). If not, fix.

- [ ] **Step 3: Commit**

```bash
git add tests/test_routine_start.py
git commit -m "test(routine): regression tests for start exception path"
```

---

## Phase 3 — routine_finish.py

Consumer wrapper: reads `state/run/preds.json` + `state/run/lessons.json`, validates, processes, executes, notifies, commits, pushes, unlocks.

### Task 10: `routine_finish.py` skeleton + status-driven scrub helper

**Files:**
- Create: `scripts/routine_finish.py`
- Test: `tests/test_routine_finish.py`

- [ ] **Step 1: Write failing tests**

Create `tests/test_routine_finish.py`:

```python
"""Tests for routine_finish.py — the run-completion wrapper.

Structural guarantees protected by these tests:
  - SCHEMA_FAIL path still pushes the marker deletion to origin/master.
  - Scrub never crashes on pathological file combinations.
  - Newly-authored files are unstaged (not git-checkout'd from HEAD).
  - Modified tracked files are restored to HEAD before commit.
  - Commit contains only state/** + references/failure_log.md.
  - notifications run before marker delete.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

from scripts import routine_finish as rf


def _init_git_repo(path, remote_path=None):
    subprocess.run(["git", "init", "-b", "master"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=path, check=True)
    (path / "README.md").write_text("x")
    (path / "execute.py").write_text("# real module\n")
    (path / "state").mkdir()
    (path / "state" / ".gitkeep").touch()
    (path / "references").mkdir()
    (path / "references" / "failure_log.md").write_text("# Failure Log\n")
    subprocess.run(["git", "add", "."], cwd=path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=path, check=True, capture_output=True)
    if remote_path:
        subprocess.run(["git", "init", "--bare", "-b", "master"], cwd=remote_path, check=True, capture_output=True)
        subprocess.run(["git", "remote", "add", "origin", str(remote_path)], cwd=path, check=True)
        subprocess.run(["git", "push", "-u", "origin", "master"], cwd=path, check=True, capture_output=True)


def test_scrub_modified_tracked_file_restores_from_head(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    # Claude "modified" execute.py
    (work / "execute.py").write_text("# hallucinated helpful patch\n")
    subprocess.run(["git", "add", "execute.py"], cwd=work, check=True)

    summary = rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    # execute.py matches HEAD again
    assert (work / "execute.py").read_text() == "# real module\n"
    # summary classifies it
    assert any(f["path"] == "execute.py" and f["action"] == "restore_tracked" for f in summary["restored_files"])


def test_scrub_newly_added_file_only_unstaged_not_crashed(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    # Claude authored a new file and staged it
    (work / "scripts").mkdir(exist_ok=True)
    (work / "scripts" / "new_helper.py").write_text("# oh no\n")
    subprocess.run(["git", "add", "scripts/new_helper.py"], cwd=work, check=True)

    # This would crash if we naively called `git checkout HEAD -- scripts/new_helper.py`
    summary = rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    # The file remains on disk (as untracked)
    assert (work / "scripts" / "new_helper.py").exists()
    # Not staged any more
    staged = subprocess.run(
        ["git", "diff", "--cached", "--name-only"], cwd=work, capture_output=True, text=True
    ).stdout.strip()
    assert "new_helper.py" not in staged


def test_scrub_deleted_file_restored(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "README.md").unlink()
    subprocess.run(["git", "add", "-A"], cwd=work, check=True)

    rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    assert (work / "README.md").exists()


def test_scrub_allowlisted_changes_preserved(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "state" / "bankroll.json").write_text('{"bankroll": 1000}')
    (work / "references" / "failure_log.md").write_text("# Failure Log\n\nnew row\n")

    rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    assert (work / "state" / "bankroll.json").read_text() == '{"bankroll": 1000}'
    assert "new row" in (work / "references" / "failure_log.md").read_text()


def test_scrub_pathological_combination_never_crashes(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    # Modified tracked
    (work / "execute.py").write_text("# modded\n")
    # New staged
    (work / "new_top_level.py").write_text("x")
    # Deleted tracked
    (work / "README.md").unlink()
    # Untracked
    (work / "notes.md").write_text("claude notes")
    subprocess.run(["git", "add", "-A"], cwd=work, check=True)

    # Must not raise
    summary = rf.scrub_working_tree(allowlist=["state/", "references/failure_log.md"])

    # State is clean enough that pull --rebase would succeed
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=work, capture_output=True, text=True
    ).stdout
    # Only the untracked notes.md should remain in status
    assert "notes.md" in status
    assert "execute.py" not in status
    assert "new_top_level.py" in status  # now untracked
    assert "README.md" not in status
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_finish.py -v`
Expected: FAIL (`routine_finish` module missing).

- [ ] **Step 3: Create routine_finish.py with scrub**

Create `scripts/routine_finish.py`:

```python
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
    NUL-separated, two-char status code, one space, path."""
    entries: List[Tuple[str, str]] = []
    tokens = out.split("\0")
    for tok in tokens:
        if not tok:
            continue
        # Format: "XY path" where X=index, Y=worktree
        code = tok[:2]
        path = tok[3:]
        entries.append((code, path))
    return entries


def scrub_working_tree(allowlist: List[str]) -> Dict[str, Any]:
    """Clean the working tree of all disallowed changes so the next
    `git pull --rebase` won't abort.

    Classes (per `git status --porcelain`):
      - ` M`, `M `, `MM`  modified tracked       → unstage + restore from HEAD
      - `A `, `AM`        newly added            → unstage only (not in HEAD)
      - ` D`, `D `        deleted tracked        → unstage + restore from HEAD
      - `??`              untracked              → ignored on disk, logged
    """
    porcelain = _run_git("status", "--porcelain=v1", "-z", check=False).stdout
    entries = _parse_porcelain(porcelain)

    restored: List[Dict[str, str]] = []
    untracked: List[str] = []

    for code, path in entries:
        if _path_allowed(path, allowlist):
            continue

        index_flag = code[0]
        work_flag = code[1] if len(code) > 1 else " "

        if code == "??":
            untracked.append(path)
            continue

        # Unstage first (always safe even if not staged)
        if index_flag != " ":
            _run_git("restore", "--staged", path, check=False)

        # Restore working tree from HEAD only if HEAD has the path
        if index_flag == "A":
            # Newly added to index — HEAD does not have it, do not checkout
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

    return {"restored_files": restored, "untracked_files_ignored": untracked}
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_routine_finish.py -v -k scrub`
Expected: all scrub tests PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_finish.py tests/test_routine_finish.py
git commit -m "feat(routine): status-driven scrub that never crashes on new files"
```

---

### Task 11: `_commit_and_push` helper with rebase-retry

**Files:**
- Modify: `scripts/routine_finish.py`
- Test: `tests/test_routine_finish.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_routine_finish.py`:

```python
def test_commit_and_push_includes_state_and_failure_log(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "state" / "bankroll.json").write_text('{"bankroll": 2000}')
    (work / "references" / "failure_log.md").write_text("# Failure Log\n\nupdated\n")

    result = rf.commit_and_push()

    assert result["committed"] is True
    assert result["pushed"] is True

    # Pushed to origin
    ref = subprocess.run(
        ["git", "--git-dir", str(remote), "log", "-1", "--format=%s", "master"],
        capture_output=True, text=True, check=True,
    ).stdout
    assert "routine run" in ref


def test_commit_and_push_excludes_files_outside_allowlist(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "state" / "bankroll.json").write_text("x")
    (work / "execute.py").write_text("# Claude patched this")
    subprocess.run(["git", "add", "-A"], cwd=work, check=True)

    result = rf.commit_and_push()
    assert result["committed"] is True

    # execute.py in the last commit? It should have been scrubbed out.
    committed_files = subprocess.run(
        ["git", "log", "-1", "--name-only", "--format="],
        cwd=work, capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    committed_files = [f for f in committed_files if f]
    assert "execute.py" not in committed_files


def test_commit_and_push_empty_diff_is_noop(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    result = rf.commit_and_push()
    assert result["committed"] is False
    # Nothing to push, but no failure
    assert result["pushed"] is False


def test_commit_and_push_retries_once_on_rejection(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)

    (work / "state" / "bankroll.json").write_text("x")

    # Inject a rival push between our first and second push attempts
    rival = tmp_path / "rival"
    rival.mkdir()
    subprocess.run(["git", "clone", str(remote), str(rival)], check=True, capture_output=True)
    (rival / "rival.txt").write_text("r")
    subprocess.run(["git", "add", "rival.txt"], cwd=rival, check=True)
    subprocess.run(["git", "-c", "user.email=r@r", "-c", "user.name=r",
                    "commit", "-m", "rival"], cwd=rival, check=True, capture_output=True)
    subprocess.run(["git", "push", "origin", "master"], cwd=rival, check=True, capture_output=True)

    result = rf.commit_and_push()

    # First push rejected → pull-rebase → second push succeeds
    assert result["committed"] is True
    assert result["pushed"] is True
    assert result["retries"] == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_finish.py -v -k commit_and_push`
Expected: FAIL.

- [ ] **Step 3: Implement commit_and_push**

Add to `scripts/routine_finish.py`:

```python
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
```

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_routine_finish.py -v -k commit_and_push`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_finish.py tests/test_routine_finish.py
git commit -m "feat(routine): commit_and_push helper with scrub + rebase-retry"
```

---

### Task 12: Schema validation → SCHEMA_FAIL path (uses commit_and_push)

**Files:**
- Modify: `scripts/routine_finish.py`
- Test: `tests/test_routine_finish.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_routine_finish.py`:

```python
def _valid_pred_row():
    return {
        "market_id": "m1",
        "question": "Q?",
        "p_model": 0.6,
        "p_market": 0.4,
        "edge": 0.2,
        "side": "YES",
        "confidence": "HIGH",
        "reasoning": {
            "base_rate": "b", "key_evidence_for": ["x"],
            "key_evidence_against": [], "crowd_signal": "c",
            "bias_check": "ok", "final_reasoning": "tl",
        },
        "sources_used": 10,
        "skip_trade": False,
        "skip_reason": None,
    }


def _setup_run_workspace(tmp_path, monkeypatch):
    work = tmp_path / "work"
    remote = tmp_path / "remote.git"
    work.mkdir()
    _init_git_repo(work, remote)
    monkeypatch.chdir(work)
    monkeypatch.setenv("MANIFOLD_API_KEY", "fake")
    os.makedirs("state/run", exist_ok=True)
    # Write a marker so we can check whether finish.py deletes it
    Path(MARKER).write_text("run_ts")
    return work, remote

# Marker constant for readability in tests
MARKER = "state/run_in_progress.marker"


def test_missing_preds_file_triggers_schema_fail_and_releases_marker_on_origin(tmp_path, monkeypatch):
    work, remote = _setup_run_workspace(tmp_path, monkeypatch)

    # No preds.json written

    # Silence notifications
    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda *a, **kw: True)

    rc = rf.main()
    assert rc == 1

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["state"] == "SCHEMA_FAIL"
    assert any("preds.json" in e for e in report["errors"])
    assert report["execute_ran"] is False
    assert report["marker_released"] is True

    # Marker gone locally
    assert not os.path.exists(MARKER)

    # And gone on origin (the critical guarantee)
    remote_ls = subprocess.run(
        ["git", "--git-dir", str(remote), "ls-tree", "master",
         MARKER],
        capture_output=True, text=True, check=True,
    ).stdout
    assert remote_ls == ""


def test_schema_violation_triggers_schema_fail_no_execute(tmp_path, monkeypatch):
    work, _remote = _setup_run_workspace(tmp_path, monkeypatch)

    bad = _valid_pred_row()
    del bad["p_model"]
    with open("state/run/preds.json", "w") as f:
        json.dump([bad], f)

    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "notify", lambda *a, **kw: True)

    call_log = []
    import execute as exec_mod
    monkeypatch.setattr(exec_mod, "execute_prediction",
                        lambda *a, **kw: call_log.append(a) or {"status": "PLACED"})

    rc = rf.main()
    assert rc == 1
    assert call_log == [], "execute_prediction must not be called on SCHEMA_FAIL"

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["state"] == "SCHEMA_FAIL"
    assert report["execute_ran"] is False
    assert not os.path.exists(MARKER)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_finish.py -v -k schema_fail`
Expected: FAIL (no `main()` in finish.py yet).

- [ ] **Step 3: Implement SCHEMA_FAIL path**

Add to `scripts/routine_finish.py`:

```python
from scripts.routine_schemas import validate_predictions, validate_lessons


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


def _handle_schema_fail(errors: List[str], run_start: str) -> int:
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
    commit_and_push()
    print(f"[ROUTINE-FINISH] SCHEMA_FAIL: {len(errors)} errors")
    for e in errors[:10]:
        print(f"  - {e}")
    return 1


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


def main() -> int:
    run_start = _utc_iso()
    try:
        preds, lessons, errors = _load_and_validate()
        if errors:
            return _handle_schema_fail(errors, run_start)
        # Happy path is filled in by later tasks.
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
            commit_and_push()
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_routine_finish.py -v -k schema_fail`
Expected: both PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_finish.py tests/test_routine_finish.py
git commit -m "feat(routine): SCHEMA_FAIL path releases marker via commit+push"
```

---

### Task 13: Post-mortem correlation-based processing

**Files:**
- Modify: `scripts/routine_finish.py`
- Test: `tests/test_routine_finish.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_routine_finish.py`:

```python
def _write_pending_stubs(stubs):
    os.makedirs("state", exist_ok=True)
    with open("state/pending_postmortems.jsonl", "w") as f:
        for s in stubs:
            f.write(json.dumps(s) + "\n")


def _valid_lesson(market_id="m1"):
    return {
        "market_id": market_id,
        "date": "2026-04-21",
        "question": "Q?",
        "predicted": 0.7,
        "outcome": 0,
        "loss": 5.0,
        "category": "overconfidence",
        "lesson": "We overweighted Reddit.",
    }


def test_all_lessons_matched_clears_pending(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m1", "question": "Q1?", "predicted": 0.7, "actual": 0, "queued_at": "t"},
        {"market_id": "m2", "question": "Q2?", "predicted": 0.3, "actual": 1, "queued_at": "t"},
    ])

    result = rf.process_lessons([_valid_lesson("m1"), _valid_lesson("m2")])

    assert result["stubs_pending_at_start"] == 2
    assert result["lessons_received"] == 2
    assert result["lessons_matched"] == 2
    assert result["lessons_orphaned"] == 0
    assert result["stubs_remaining_after"] == 0
    # File empty or removed
    remaining = []
    if os.path.exists("state/pending_postmortems.jsonl"):
        remaining = [json.loads(l) for l in open("state/pending_postmortems.jsonl") if l.strip()]
    assert remaining == []


def test_partial_match_preserves_unprocessed(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m1", "question": "Q1?", "predicted": 0.7, "actual": 0, "queued_at": "t"},
        {"market_id": "m2", "question": "Q2?", "predicted": 0.3, "actual": 1, "queued_at": "t"},
        {"market_id": "m3", "question": "Q3?", "predicted": 0.5, "actual": 0, "queued_at": "t"},
    ])

    # Claude only produced 2 of 3 lessons — for m1 and m3
    result = rf.process_lessons([_valid_lesson("m1"), _valid_lesson("m3")])

    assert result["lessons_matched"] == 2
    assert result["stubs_remaining_after"] == 1

    remaining = [json.loads(l) for l in open("state/pending_postmortems.jsonl") if l.strip()]
    assert len(remaining) == 1
    assert remaining[0]["market_id"] == "m2"


def test_orphan_lesson_logged_not_appended(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m1", "question": "Q1?", "predicted": 0.7, "actual": 0, "queued_at": "t"},
    ])

    # Claude invented "m_ghost"
    result = rf.process_lessons([_valid_lesson("m_ghost")])

    assert result["lessons_matched"] == 0
    assert result["lessons_orphaned"] == 1
    assert result["stubs_remaining_after"] == 1  # m1 untouched

    # failure_log.md not touched (no rows appended)
    log = open("references/failure_log.md").read() if os.path.exists("references/failure_log.md") else ""
    assert "m_ghost" not in log


def test_no_lessons_no_change(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m1", "question": "Q1?", "predicted": 0.7, "actual": 0, "queued_at": "t"},
    ])

    result = rf.process_lessons(None)

    assert result["lessons_received"] == 0
    assert result["stubs_remaining_after"] == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_finish.py -v -k "lessons or pending or orphan"`
Expected: FAIL (`process_lessons` doesn't exist).

- [ ] **Step 3: Implement process_lessons**

Add to `scripts/routine_finish.py`:

```python
from scripts.postmortem_writer import append_failure_row, load_pending
from scripts.log_paths import pending_postmortems_path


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
```

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_routine_finish.py -v -k "lessons or pending or orphan"`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_finish.py tests/test_routine_finish.py
git commit -m "feat(routine): correlation-based post-mortem processing preserves unprocessed stubs"
```

---

### Task 14: Execute predictions loop + notifications + happy-path main

**Files:**
- Modify: `scripts/routine_finish.py`
- Test: `tests/test_routine_finish.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_routine_finish.py`:

```python
def test_happy_path_runs_execute_per_prediction_then_notifies_then_deletes_marker(
    tmp_path, monkeypatch
):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)

    preds = [_valid_pred_row(), _valid_pred_row()]
    preds[1]["market_id"] = "m2"
    with open("state/run/preds.json", "w") as f:
        json.dump(preds, f)

    # Stub execute.execute_prediction
    exec_calls = []
    import execute as exec_mod
    monkeypatch.setattr(
        exec_mod, "execute_prediction",
        lambda p: exec_calls.append(p["market_id"]) or {"status": "PLACED", "market_id": p["market_id"]},
    )

    # Capture notify ordering
    order = []
    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "send_summary_from_state", lambda: order.append("summary") or True)
    monkeypatch.setattr(notify_mod, "send_daily_digest_if_due", lambda: order.append("daily") or True)

    rc = rf.main()
    assert rc == 0
    assert exec_calls == ["m1", "m2"]

    # summary fires while marker is still present; marker deleted *after*
    assert order.index("summary") < order.index("daily")
    assert not os.path.exists(MARKER)

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["state"] == "COMPLETED"
    assert report["predictions_processed"] == 2
    assert report["outcomes"]["PLACED"] == 2
    # Absence checks (from Round 2 fix)
    assert "push_result" not in report
    assert "commit_sha" not in report


def test_empty_preds_array_commits_and_deletes_marker(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    with open("state/run/preds.json", "w") as f:
        json.dump([], f)

    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "send_summary_from_state", lambda: True)
    monkeypatch.setattr(notify_mod, "send_daily_digest_if_due", lambda: True)

    rc = rf.main()
    assert rc == 0
    assert not os.path.exists(MARKER)

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["state"] == "COMPLETED"
    assert report["predictions_processed"] == 0
    assert report["outcomes"] == {"PLACED": 0, "BLOCKED": 0, "SKIPPED": 0}


def test_lessons_feed_happy_path_end_to_end(tmp_path, monkeypatch):
    work, _ = _setup_run_workspace(tmp_path, monkeypatch)
    _write_pending_stubs([
        {"market_id": "m_loss", "question": "Q?", "predicted": 0.8, "actual": 0, "queued_at": "t"},
    ])
    with open("state/run/preds.json", "w") as f:
        json.dump([], f)
    with open("state/run/lessons.json", "w") as f:
        json.dump([_valid_lesson("m_loss")], f)

    import execute as exec_mod
    monkeypatch.setattr(exec_mod, "execute_prediction", lambda p: {"status": "PLACED"})
    import scripts.notify as notify_mod
    monkeypatch.setattr(notify_mod, "send_summary_from_state", lambda: True)
    monkeypatch.setattr(notify_mod, "send_daily_digest_if_due", lambda: True)

    rc = rf.main()
    assert rc == 0

    # Failure row landed
    assert "We overweighted Reddit" in open("references/failure_log.md").read()
    # Pending cleared
    assert not os.path.exists("state/pending_postmortems.jsonl") or \
        open("state/pending_postmortems.jsonl").read().strip() == ""

    with open("state/run/report.json") as f:
        report = json.load(f)
    assert report["postmortems"]["lessons_matched"] == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_routine_finish.py -v -k "happy_path or empty_preds_array or lessons_feed"`
Expected: FAIL (main still incomplete).

- [ ] **Step 3: Fill in happy path of main()**

Replace the body of `main()` in `scripts/routine_finish.py`:

```python
def _execute_predictions(preds: List[Dict]) -> Tuple[List[Dict], Dict[str, int]]:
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


def _send_notifications() -> Dict[str, str]:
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
    run_start = _utc_iso()
    try:
        preds, lessons, errors = _load_and_validate()
        if errors:
            return _handle_schema_fail(errors, run_start)

        postmortem_summary = process_lessons(lessons)
        exec_results, outcomes = _execute_predictions(preds)
        notif_summary = _send_notifications()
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
        _atomic_write_json(REPORT_PATH, report)

        cp = commit_and_push()
        report["scrub"] = cp["scrub"]
        _atomic_write_json(REPORT_PATH, report)
        print(f"[ROUTINE-FINISH] COMPLETED predictions={len(preds)} outcomes={outcomes} "
              f"pushed={cp['pushed']} retries={cp.get('retries',0)}")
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
            commit_and_push()
        except Exception:
            pass
        return 1
```

- [ ] **Step 4: Run tests to verify pass**

Run: `pytest tests/test_routine_finish.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add scripts/routine_finish.py tests/test_routine_finish.py
git commit -m "feat(routine): happy-path finish main wires execute + notify + commit"
```

---

### Task 15: Verify full existing test suite still green

**Files:** (none modified)

- [ ] **Step 1: Run the entire test suite**

Run: `pytest tests/ -v`
Expected: all tests PASS (existing 203 + new ~54 = ~257 tests).

- [ ] **Step 2: If any existing test failed, investigate**

Any failure here means the new modules inadvertently broke something (e.g., a side-effect import of `resolve`, `scanner`, or `execute`). Address before moving on — no rewrites should bleed into unrelated tests.

- [ ] **Step 3: Commit (if any fixes were needed)**

```bash
git add -A
git commit -m "fix(routine): [describe fix if any test regressed]"
```

If no fixes were needed, skip the commit.

---

## Phase 4 — Prompt + documentation rewrites

### Task 16: Rewrite `CLOUD_PROMPT.md`

**Files:**
- Modify: `.claude/skills/polybot-run/CLOUD_PROMPT.md`

- [ ] **Step 1: Replace entire file contents**

Open `.claude/skills/polybot-run/CLOUD_PROMPT.md` and replace its contents with:

```markdown
# PolyBot — Cloud Routine Prompt

This prompt runs inside a Claude Code Routine on a 6h schedule. All lifecycle
is deterministic Python; Claude's only job is research + prediction +
post-mortem lesson prose.

## Absolute rules

1. Your only writable artifacts are `state/run/preds.json` and
   `state/run/lessons.json`. Do not modify any `.py`, test, config, or
   committed file.
2. If any step exits non-zero, stop immediately and report. Do not patch,
   do not retry.
3. All other trading-safety rules are enforced structurally by the two
   wrapper scripts. You cannot violate them.

---

```
# Step 0 — Install deps (Bash, before any Python process)
pip install -q -r requirements.txt

# Step 1 — Setup (Python)
python scripts/routine_start.py
```

After step 1 returns, read `state/run/status.json`.
  - If `"state": "READY"` → proceed to step 2.
  - If `"state": "DISABLED"` → print the reason and stop.
  - If `"state": "FAILED"` → print the reason and stop.
  - Non-zero exit code from step 1 → stop immediately (status.json may be stale).

## Step 2 — Reason and produce JSON

Read historical context for calibration:
  - `references/failure_log.md`
  - `state/performance.md`

Read the run's working data:
  - `state/run/markets.json`
  - `state/run/pending_postmortems.json`

**For each post-mortem stub in `pending_postmortems.json`:**
Write a lesson paragraph + one-line takeaway. Append one object to the array
in `state/run/lessons.json` matching this schema (dates in YYYY-MM-DD):

```json
{
  "market_id": "<same as stub>",
  "date": "2026-04-21",
  "question": "<stub.question>",
  "predicted": 0.70,
  "outcome": 0,
  "loss": 5.0,
  "category": "overconfidence | bad_prediction | external_shock | other",
  "lesson": "<one paragraph explaining what went wrong and the takeaway>"
}
```

If there are no stubs, do not create `lessons.json`.

**For each market in `markets.json`:**

1. Craft 2-3 natural-language search queries.
2. `WebFetch` authoritative sources; extract specific facts.
3. `python scripts/reddit_fetch.py --question "<text>" --limit 5` — interpret sentiment.
4. `python scripts/rss_fetch.py --question "<text>" --limit 8` — read headlines.
5. Target ≥8 sources; below that, set `skip_trade: true` with `skip_reason`.
6. Work through the framework (question parsing → base rate → evidence
   inventory → crowd signal → bias check → probability).

Emit one prediction object per market into the array in `state/run/preds.json`:

```json
{
  "market_id": "...",
  "question": "...",
  "p_model": 0.67,
  "p_market": 0.49,
  "edge": 0.18,
  "side": "YES",
  "confidence": "HIGH",
  "reasoning": {
    "base_rate": "...",
    "key_evidence_for": ["..."],
    "key_evidence_against": ["..."],
    "crowd_signal": "...",
    "bias_check": "...",
    "final_reasoning": "one-line tl;dr shown in dashboard"
  },
  "sources_used": 24,
  "skip_trade": false,
  "skip_reason": null
}
```

Set `skip_trade: true` with a non-empty `skip_reason` if confidence is
`VERY_LOW`, sources < 8, or the question is unresolvable/ambiguous.

## Step 3 — Finish (Python)

```
python scripts/routine_finish.py
```

Then read `state/run/report.json` and print:
  - State (COMPLETED / SCHEMA_FAIL / CRASHED)
  - Outcomes breakdown (PLACED / BLOCKED / SKIPPED counts)
  - Bankroll, open positions, exposure percentage
  - Post-mortem stats (matched / orphaned / remaining)
  - stdout lines from the finish script for commit + push outcome

Then exit. Do not loop. Do not start a second cycle.
```

- [ ] **Step 2: Commit**

```bash
git add .claude/skills/polybot-run/CLOUD_PROMPT.md
git commit -m "docs(routine): rewrite CLOUD_PROMPT.md to 3-step data-only contract"
```

---

### Task 17: Rewrite `SKILL.md`

**Files:**
- Modify: `.claude/skills/polybot-run/SKILL.md`

- [ ] **Step 1: Replace entire file contents**

Open `.claude/skills/polybot-run/SKILL.md` and replace contents with:

```markdown
---
name: polybot-run
description: Execute one full PolyBot trading cycle — pre-flight, scan, gather, predict, validate, execute, log. Invoked on a 6-hour cron schedule via Claude Code's /schedule.
---

# PolyBot Trading Cycle (local + cloud)

You are running one PolyBot trading cycle. All lifecycle is deterministic
Python; your job is research + prediction + post-mortem lesson prose.

## Working directory

Local Mac: `/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/`
Cloud: the routine's fresh clone (CWD is already the repo root).

## Absolute rules

1. Your only writable artifacts are `state/run/preds.json` and
   `state/run/lessons.json`. Do not modify any `.py`, test, config, or
   committed file.
2. If any step exits non-zero, stop immediately and report. Do not patch,
   do not retry.

## Step 0 — Install deps (Bash, before any Python)

```bash
pip install -q -r requirements.txt
```

## Step 1 — Setup

```bash
python scripts/routine_start.py
```

After step 1 returns, read `state/run/status.json`:
  - `"state": "READY"` → proceed.
  - `"state": "DISABLED"` or `"FAILED"` → print reason and stop.
  - Non-zero exit → stop immediately.

## Step 2 — Reason and produce JSON

Read historical context: `references/failure_log.md`, `state/performance.md`.

Read the run's working data: `state/run/markets.json`,
`state/run/pending_postmortems.json`.

For each post-mortem stub, write a lesson to the array in
`state/run/lessons.json` (schema: `market_id`, `date`, `question`,
`predicted`, `outcome` 0/1, `loss`, `category`, `lesson`).

For each market, research (WebFetch + `scripts/reddit_fetch.py` +
`scripts/rss_fetch.py`), reason through the framework, emit one prediction
to the array in `state/run/preds.json` (schema: `market_id`, `question`,
`p_model`, `p_market`, `edge`, `side` YES/NO, `confidence`, `reasoning`
dict, `sources_used`, `skip_trade`, `skip_reason`).

Set `skip_trade: true` with a non-empty `skip_reason` when confidence is
VERY_LOW, sources < 8, or the question is unresolvable.

## Step 3 — Finish

```bash
python scripts/routine_finish.py
```

Then read `state/run/report.json` and print the summary (outcomes,
bankroll, open positions, post-mortem stats). Exit.

Do not loop. Do not start a second cycle.
```

- [ ] **Step 2: Commit**

```bash
git add .claude/skills/polybot-run/SKILL.md
git commit -m "docs(routine): rewrite SKILL.md to mirror 3-step cloud prompt"
```

---

### Task 18: Update `CLAUDE.md` with 2026-04-21 section

**Files:**
- Modify: `CLAUDE.md`

- [ ] **Step 1: Append new section**

Open `CLAUDE.md` and append (after the "2026-04-20" section and before "## Cloud deployment — Claude Code Routines (decided path)"):

```markdown
## 2026-04-21 — routine lockdown

**Trigger:** Every cloud routine from 2026-04-17 → 2026-04-20 traced its incident to Claude-in-cloud deviating from a multi-step prompt while handling lifecycle/plumbing work. After 4 rounds of incremental prompt hardening and regex backstops, the meta-fix: move every non-reasoning step into deterministic Python. Claude's only job in the cloud is now research + prediction.

**Architecture:**
- `scripts/routine_start.py` — wipes `state/run/`, kills switch check, env check, git identity, concurrency lock (with `HEAD~1` surgical reset on race loss), resolve + process_pending + scan + load post-mortems. Writes `state/run/status.json` (INITIALIZING → READY / DISABLED / FAILED) plus `state/run/markets.json` and `state/run/pending_postmortems.json`.
- Claude reads those three files + `references/failure_log.md` + `state/performance.md`, produces `state/run/preds.json` (predictions) and optionally `state/run/lessons.json` (post-mortem lessons).
- `scripts/routine_finish.py` — schema-validates Claude's output, runs correlation-based post-mortem processing (preserves unmatched stubs), calls `execute.execute_prediction()` per prediction, sends notifications (ordered: summary → daily → marker delete), scrubs working tree (status-porcelain-driven; handles modified tracked / newly-added / deleted / untracked cleanly), commits allowlist (`state/**` + `references/failure_log.md`), pushes with one rebase-retry.
- `scripts/routine_schemas.py` — JSON-schema validators for the contract.

**Absolute rules enforced structurally (no longer prompt-only):**
- Claude can only write to `state/run/preds.json` + `state/run/lessons.json` — everything else is scrubbed before commit.
- SCHEMA_FAIL path (malformed prediction JSON) still pushes the marker deletion to origin (prevents 2h lock deadlock from a hallucinated JSON key).
- Commit allowlist enforced by scrub + explicit stage, never by prompt text.

**Cloud prompt (`CLOUD_PROMPT.md`) and local `SKILL.md`** both dropped to a three-step form:
1. `pip install` (bash) + `python scripts/routine_start.py`
2. Claude reads working data + writes `preds.json` / `lessons.json`
3. `python scripts/routine_finish.py` + print summary from `report.json`

**Spec:** `docs/superpowers/specs/2026-04-21-routine-lockdown.md`
**Plan:** `docs/superpowers/plans/2026-04-21-routine-lockdown-implementation.md`

**Files NOT touched:** `execute.py`, `resolve.py`, `scanner.py`, `validate_risk.py`, `position_registry.py`, `bankroll.py`, `do_not_trade.py`, `clients/*`, `dashboard/*`, `scripts/calibration.py`, `scripts/notify.py`, `scripts/process_pending_actions.py`, `scripts/postmortem_writer.py`, and every existing test. All 203 prior tests still pass. ~54 new tests added across `test_routine_schemas.py`, `test_routine_start.py`, `test_routine_finish.py`.

**Legacy note:** `scripts/postmortem_writer.clear_pending()` is retained but no longer called by the routine — its blanket-delete behavior was the pre-2026-04-21 source of the "dropped unprocessed post-mortem" bug. `routine_finish.py` now rewrites `pending_postmortems.jsonl` with only the unmatched subset.
```

- [ ] **Step 2: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: document 2026-04-21 routine lockdown architecture"
```

---

## Phase 5 — Integration + Deploy

### Task 19: End-to-end local dry run

**Files:** (none modified — observation only)

- [ ] **Step 1: Seed a mock run input**

```bash
mkdir -p state/run
cat > state/run/markets.json <<'EOF'
[
  {"id": "mock_m1", "question": "Will the sun rise tomorrow?", "probability": 0.99,
   "totalLiquidity": 1000, "volume": 500, "days_to_close": 1}
]
EOF
cat > state/run/preds.json <<'EOF'
[
  {"market_id": "mock_m1", "question": "Will the sun rise tomorrow?",
   "p_model": 0.98, "p_market": 0.99, "edge": -0.01,
   "side": "YES", "confidence": "HIGH",
   "reasoning": {"base_rate": "certain", "key_evidence_for": ["physics"],
                 "key_evidence_against": [], "crowd_signal": "agreement",
                 "bias_check": "none", "final_reasoning": "tautology"},
   "sources_used": 12, "skip_trade": true, "skip_reason": "edge negative"}
]
EOF
```

- [ ] **Step 2: Run finish.py against the seeded input**

Run the finish script with stubs so no real execution or push happens (use a dry env):

```bash
POLYBOT_DISABLED=1 python scripts/routine_finish.py
```

Expected: finish.py reads preds.json, validates, calls `execute.execute_prediction` which SKIPs the edge-negative prediction, writes `state/run/report.json`. (Note: `POLYBOT_DISABLED` is honored by `routine_start.py`, not `routine_finish.py`; for the local smoke test, the finish script should still run and process the file.)

- [ ] **Step 3: Inspect the report**

```bash
cat state/run/report.json
```

Expected: `state == "COMPLETED"`, `predictions_processed == 1`, `outcomes.SKIPPED >= 1`, no `push_result` field, no `commit_sha` field.

- [ ] **Step 4: Clean up local state before pushing**

```bash
git checkout state/run/
rm -f state/run/markets.json state/run/preds.json state/run/lessons.json state/run/status.json state/run/report.json
```

- [ ] **Step 5: Commit nothing — this was observation only**

No commit needed from this task. If `state/run/` is polluted, clean it up manually.

---

### Task 20: Full test suite + push

**Files:** (none modified)

- [ ] **Step 1: Run the full test suite one more time**

```bash
pytest tests/ -v
```

Expected: all tests pass (~257 total).

- [ ] **Step 2: Push to master**

```bash
git push origin master
```

- [ ] **Step 3: Watch the next cloud run**

Open the Claude Code Routines dashboard. The next scheduled run (within 6h) should:

1. Bash pip install completes.
2. `routine_start.py` acquires the marker, runs resolve + pending + scan, writes `state/run/status.json` with `READY`.
3. Claude reads status, markets, post-mortems, failure_log, performance. Writes `preds.json` (+ optional `lessons.json`).
4. `routine_finish.py` validates, executes, notifies, deletes marker, commits + pushes.
5. ntfy summary notification arrives.
6. Dashboard shows fresh data.

- [ ] **Step 4: Confirm health criteria**

- Cloud transcript ends with `[ROUTINE-FINISH] COMPLETED ...` not `SCHEMA_FAIL` or `CRASHED`.
- `state/run/report.json` committed with `state: "COMPLETED"`.
- No phantom trades (dashboard closed-trades count matches expectations).
- No lingering marker on origin/master.

If any criterion fails, **revert the merge commit** and the old flow resumes unchanged.

---

## Self-Review Checklist

**Spec coverage:**
- [x] §5.1 `routine_start.py` — Tasks 4-9
- [x] §5.2 `routine_finish.py` — Tasks 10-14
- [x] §5.3 `routine_schemas.py` — Tasks 1-3
- [x] §5.4 `state/run/` directory — Task 4 creates it; Task 15 verifies no regressions
- [x] §4.2 Absolute rules reduction — encoded in scrub + commit_and_push (Tasks 10-11)
- [x] §6 Files changed — Tasks 16-18 update prompts + CLAUDE.md
- [x] §7 Tests — each new module ships with ~14-30 tests
- [x] §8 Migration — Task 20 covers push + cloud watch
- [x] §9 Risks — mitigated by tests per row
- [x] Round-2 fixes (failure_log allowlist, scrub working-tree, HEAD~1 reset, no push_result in report) — Tasks 11, 7, 11, 14
- [x] Round-3 fixes (SCHEMA_FAIL commit+push, HEAD~1 vs origin/master, status-driven scrub) — Tasks 12, 7, 10

**Placeholder scan:** no TBDs, no "implement later", every code step has complete code.

**Type consistency:** `acquire_lock()` returns `{"acquired": bool, "reason": str}` used in Task 8; `scrub_working_tree(allowlist)` returns `{"restored_files": [...], "untracked_files_ignored": [...]}` used in Tasks 11, 14; `commit_and_push()` returns `{"committed": bool, "pushed": bool, "retries": int, "scrub": {...}}` used in Task 14; `process_lessons(lessons)` returns `{"stubs_pending_at_start", "lessons_received", "lessons_matched", "lessons_orphaned", "stubs_remaining_after"}` used in Task 14.

Consistent across all tasks.
