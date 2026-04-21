# PolyBot Routine Lockdown — Design

**Date:** 2026-04-21
**Branch target:** `master`
**Motivation:** Every cloud routine incident (2026-04-17 → 2026-04-20) traces to Claude-in-cloud deviating from a multi-step prompt while handling lifecycle/plumbing work. Each prior fix peeled one more responsibility out of Claude's hands into Python. This spec finishes that migration: Claude in the cloud only does research + prediction; everything else is deterministic Python.

---

## 1. Problem statement

The current `CLOUD_PROMPT.md` is 289 lines. It instructs Claude-in-cloud to:

1. Acquire a concurrency lock (git marker + push)
2. Install deps, sanity-check env
3. Read and reason about pending post-mortems, then call `append_failure_row()`
4. Run `process_pending_actions.py`
5. Run `scanner.py`
6. Research each market, reason, emit prediction JSON
7. Run `execute.py`
8. Run `resolve.py`
9. Send notifications (ordered: summary before marker delete)
10. Delete marker, commit state, push

Steps 1, 2, 3 (the Python call), 4, 5, 7, 8, 9, 10 are lifecycle work that should be deterministic. Every incident to date is a deviation in one of those steps:

| Incident | Deviation |
|---|---|
| 2026-04-18 (double-close × 2 runs) | Missing concurrency lock; close via `place_order(opposite)` |
| 2026-04-18 (Mayweather re-trade) | No structural-skip memory; resolve step missing from prompt |
| 2026-04-19 12:34Z (5 phantom YES buys) | Claude interpreted `pending_actions.jsonl` as buy orders |
| 2026-04-19 (pinned exposure) | `resolve.py` not wired into the prompt |
| 2026-04-20 00:26Z (calibration blind) | Claude stopped calling `log_prediction()` after first market |
| Ongoing | Phantom dashboard trades, notification ordering, inconsistent commits |

Each fix adds prompt text ("NEVER do X"), a regex backstop in Python, or a new defensive script. The prompt keeps growing and the deviation surface keeps being rediscovered in different places.

## 2. Goals

1. **Claude-in-cloud has exactly one job: produce JSON.** Specifically: probability predictions and post-mortem lesson text.
2. **All state mutations are Python-driven.** No state file is written by Claude's tool use.
3. **The cloud prompt drops to ~30 lines**, with 3 steps and ≤3 absolute rules.
4. **All existing behavior is preserved.** Same risk gates, same notifications, same dashboard data. No feature loss.
5. **All 203 existing tests still pass.** No changes to `validate_risk.py`, `execute.py`, `resolve.py`, `scanner.py`, `position_registry.py`, `bankroll.py`, `do_not_trade.py`, `clients/*`, `dashboard/*`.

## 3. Non-goals

- Not changing prediction-quality logic, scanning criteria, or risk gates.
- Not changing Manifold client behavior or API contracts.
- Not migrating off Claude Code Routines to another scheduler.
- Not touching the dashboard UI (but data-load paths unchanged, so it benefits).
- Not resyncing with Manifold balance — `cleanup_phantom_residuals.py` remains the escape hatch.

## 4. Architecture — data-only contract with Claude

```
         bash (cloud prompt step 0)
         pip install -q -r requirements.txt
                │
                ▼
┌───────────────────────────────┐
│ scripts/routine_start.py      │  (Python, deterministic)
│  - wipe state/run/ dir        │
│  - env check                  │
│  - lock (marker + push)       │
│  - resolve.py                 │
│  - process_pending_actions.py │
│  - scanner.py → markets.json  │
│  - copy pending_postmortems   │
└───────────────┬───────────────┘
                │ writes
                ▼
        state/run/markets.json
        state/run/pending_postmortems.json
        state/run/status.json  (READY | DISABLED | FAILED)
                │
                │ Claude reads
                ▼
┌───────────────────────────────┐
│ Claude-in-cloud               │  (reasoning-only)
│  - web research               │
│  - probability prediction     │
│  - post-mortem lesson prose   │
└───────────────┬───────────────┘
                │ writes
                ▼
        state/run/preds.json
        state/run/lessons.json
                │
                │ routine_finish.py reads
                ▼
┌───────────────────────────────┐
│ scripts/routine_finish.py     │  (Python, deterministic)
│  - schema-validate inputs     │
│  - append_failure_row × N     │
│  - rewrite pending queue      │
│    (keep only unprocessed)    │
│  - execute.py per prediction  │
│  - notify --summary           │
│  - notify --daily             │
│  - delete marker              │
│  - git add state/              │
│    + references/failure_log.md │
│  - commit + push              │
│  - writes state/run/report.   │
│    json                       │
└───────────────────────────────┘
```

### 4.1 Cloud prompt structure (final form)

```
0. pip install -q -r requirements.txt
   (Bash step, before any Python process starts. Keeps dep installation
   out of a running Python interpreter.)

1. Setup.
   - Run: python scripts/routine_start.py
   - If that command exits non-zero, STOP immediately and report the
     failure (something crashed before status.json could be written).
   - On exit 0, read state/run/status.json. If "state" is "READY",
     proceed to step 2. If "state" is "DISABLED" or "FAILED", print the
     reason and stop.

2. Reason and produce JSON.
   - Read historical context for calibration:
       - references/failure_log.md (lessons from past wrong calls)
       - state/performance.md (current Brier, win rate, weak categories)
   - Read state/run/markets.json (candidate markets).
   - Read state/run/pending_postmortems.json (settled-wrong predictions).
   - For each post-mortem stub: write a lesson paragraph + one-line
     takeaway. Append to state/run/lessons.json.
   - For each market in markets.json: research (WebFetch + reddit_fetch +
     rss_fetch), reason through the framework (incorporating historical
     lessons above), emit one prediction object.
     Write the final array to state/run/preds.json.

3. Finish.
   - Run: python scripts/routine_finish.py
   - Then read state/run/report.json and print a brief summary:
     outcomes counts, bankroll, open positions, commit SHA.
```

**Two-part status check (exit code AND status.json):**

- **Non-zero exit from start.py → abort immediately.** This means start.py crashed before writing status.json (e.g., import error, unhandled exception). Any `status.json` left on disk is stale and must not be trusted. Claude's prompt enforces this explicitly.
- **Exit 0 → read status.json.** `start.py`'s first action (before any other work) is to wipe `state/run/` and write a fresh `status.json` with `{"state": "INITIALIZING"}`. By the time `start.py` returns 0, status.json has been overwritten to READY / DISABLED / FAILED. No stale file can leak through.
- **Why both:** belt-and-suspenders. Exit code catches catastrophic pre-status crashes; status.json carries the semantic signal.

### 4.2 Absolute rules (reduced from 7 → 3)

All deleted rules become structurally unreachable because Claude no longer has the opportunity to violate them:

| Old rule | Why it goes away |
|---|---|
| #1 Don't modify `.py`/tests/config | Still applies, but enforced by `routine_finish.py` rejecting any staged diff outside `state/` |
| #2 Don't patch code when something breaks | Still applies — same as #1 |
| #3 Don't retry > twice | Handled inside `execute.py` / client code |
| #4 Don't add deps | `routine_start.py` does the pip install; Claude never touches deps |
| #5 Commit must only contain `state/` | `routine_finish.py` does the commit with strict filter |
| #6 Never `place_order(opposite)` as close | `routine_finish.py` never exposes close logic to Claude |
| #7 Never author `MANUAL_CLOSE` rows | Same — trade-row writes are Python-only |

New short rule set:

1. Do not modify any `.py`, test, config, or committed file. Your writable artifacts are `/tmp/polybot_*.json` only.
2. If a step exits non-zero, stop and report. Do not patch, do not retry.
3. All other trading safety rules are enforced structurally by the two wrapper scripts — you cannot violate them even if you tried.

## 5. New modules

### 5.1 `scripts/routine_start.py`

**Purpose:** Single command that sets up the run. Deterministic. No trade decisions.

**Responsibilities (in order):**

1. **Wipe and reinitialize `state/run/`.** FIRST ACTION. Delete any existing files in `state/run/`, recreate the directory, write `status.json = {"state": "INITIALIZING", "run_start": "<iso>"}`. Prevents stale READY files from being mistaken as fresh.
2. **Kill switch.** If `STOP` file exists or `POLYBOT_DISABLED=1`, overwrite `status.json = {"state": "DISABLED", "reason": "..."}` and exit 0.
3. **Env check.** If `MANIFOLD_API_KEY` missing, write `status=FAILED, reason="MANIFOLD_API_KEY missing"` and exit 1.
4. **Git identity.** Set `polybot@noreply.local` / `PolyBot Routine` (idempotent).
5. **Concurrency lock.** Pull-rebase, check marker age, write fresh marker, commit locally, push.
   - **Push succeeds:** proceed.
   - **Push rejected (lock race lost):** discard ONLY the marker commit we just made with `git reset --hard HEAD~1`. This rewinds exactly one commit. **Do not** use `git reset --hard origin/master` — on laptop invocations, the developer may have legitimate unpushed commits locally (pull-rebase brings remote + replays local work), and matching to origin would wipe all of them. `HEAD~1` is surgical: we know we created exactly one commit in this step, so dropping exactly one commit leaves everything else intact. Then write `status=DISABLED, reason="lock race lost"` and exit 0.
   - **Marker age check:** if an existing marker is < 2h old, another run is active — same behavior as today, exit 0 cleanly without writing a new marker.
   (Same mechanism as today, just moved into Python with a surgical cleanup on race loss.)
6. **Resolve settled markets.** Call `resolve.run_resolve()` as a function (not subprocess) so exceptions bubble up.
7. **Process pending actions.** Call `scripts.process_pending_actions.run()` as a function.
8. **Scan.** Call `scanner.run_scan(top=8)` as a function. Write results to `state/run/markets.json`.
9. **Load post-mortems.** Read `state/pending_postmortems.jsonl` via `scripts.postmortem_writer.load_pending()`. Write to `state/run/pending_postmortems.json`.
10. **Write READY status.** Overwrite `status.json = {"state": "READY", "markets_count": N, "postmortems_count": M, "run_start": "<iso>", "resolve_summary": {...}, "pending_actions_summary": {...}}`.

**Note on pip install:** `routine_start.py` does NOT install dependencies. Dependency installation is a separate Bash step in the cloud prompt (step 0), executed *before* any Python process starts. Rationale: it is unsafe to mutate a running Python process's library environment mid-run — cached `sys.modules` can desync from installed packages, producing erratic behavior. Keeping pip install outside the Python runtime eliminates that class of bug.

**Failure mode:** any step raising → write `status=FAILED, reason=<stringified exc>, traceback=<tb>`, exit 1. Claude sees the failure in step 1 of the prompt and stops cleanly.

**CLI:**
```
python scripts/routine_start.py            # run normally
python scripts/routine_start.py --dry-run  # skip lock push + api calls, exercise wiring
```

### 5.2 `scripts/routine_finish.py`

**Purpose:** Single command that consumes Claude's outputs and completes the run.

**Responsibilities (in order):**

1. **Read Claude outputs.**
   - `state/run/preds.json` — required (may be empty array).
   - `state/run/lessons.json` — optional (absent = no post-mortems this run).

2. **Schema validation.** Use `scripts/routine_schemas.py`. On any violation:
   - Write `report.json = {"state": "SCHEMA_FAIL", "errors": [...]}`.
   - Send anomaly notification.
   - Delete the marker file locally.
   - **Run the full commit + push subroutine from step 8** (including scrub and rebase-retry on reject). The marker deletion MUST reach `origin/master`, otherwise the next cloud instance sees the marker still in place and aborts for the 2h TTL — a hallucinated JSON key would lock out the whole loop for hours.
   - Exit 1.

   Do NOT run execute.py on partial output. Lock is released on the *remote* because no trades were placed — nothing the next run could collide with.

   **Implementation note:** the commit+push logic of step 8 is extracted into a helper `_commit_and_push(report, allowlist)` so both the happy path and the SCHEMA_FAIL path use the exact same, tested code — no two code paths that both need to get the push right.

3. **Process post-mortems (correlation-based, no blanket clear).**
   - Read the currently-pending stubs from `state/pending_postmortems.jsonl` (source of truth).
   - For each lesson object in `lessons.json`, resolve the matching stub by `market_id`. If a lesson has no matching stub (e.g., Claude hallucinated one), log a warning and skip it — do not append a failure row.
   - For each successfully-matched lesson: `postmortem_writer.append_failure_row(...)`.
   - **Rewrite** `state/pending_postmortems.jsonl` keeping only stubs whose `market_id` was NOT processed. Use the atomic temp-file + rename pattern. This replaces `clear_pending()` — if Claude processed 2 of 3 stubs, the 1 unprocessed stub survives to the next run.
   - Track processed / unprocessed / orphan-lesson counts in the report.

4. **Execute predictions.** For each prediction, call `execute.execute_prediction(pred)` (same function the current CLI uses — no behavior change). Collect results.

5. **Send notifications.** `notify.send_summary_from_state()` + `notify.send_daily_digest_if_due()`. Order matters: summary first while marker is still present.

6. **Release lock.** Delete `state/run_in_progress.marker`.

7. **Write report.** `state/run/report.json` with per-prediction outcomes, counts, bankroll, notifications sent, post-mortem processed/orphan counts. **Does NOT contain `push_result`** — the report is written and included in the commit *before* the push, so it cannot honestly describe the push's outcome. Push success/failure is printed to stdout and surfaced via Claude's step-3 summary only. The commit SHA is also deliberately omitted here (the commit hasn't happened yet at this point); see step 8.

8. **Commit state.** Stage the allowlist (`state/` + `references/failure_log.md`). Scrub anything not on the allowlist. `git diff --cached --quiet || git commit` → `git push`. If push rejected: `git pull --rebase origin master && git push`, one retry.

   **Commit allowlist:**
   - `state/**` — bankroll, positions, JSONL history, `state/run/*`, marker (if present)
   - `references/failure_log.md` — post-mortem table appended by `append_failure_row`

   **Scrub protocol (status-driven, three cases):**
   Unstaging alone is not sufficient. A modified-but-unstaged file leaves the working tree dirty, which makes the next run's `git pull --rebase origin master` abort with *"cannot pull with rebase: You have unstaged changes"* — bricking the loop until human intervention. But `git checkout HEAD -- <path>` also cannot be applied blindly: if Claude stages a brand-new file (`scripts/new_helper.py`), that path does not exist in HEAD and the checkout will fatal-exit, crashing finish.py *before* it commits or releases the lock.

   Use `git status --porcelain -z` to classify every changed path outside the allowlist, then handle each class explicitly:

   1. **Modified tracked file** (status like ` M`, `M `, `MM`): `git restore --staged <path>` then `git checkout HEAD -- <path>`. The checkout is safe here because the file *does* exist in HEAD.
   2. **Newly staged file** (status `A ` or `AM`): `git restore --staged <path>` only. This drops the file from the index; the file remains on disk as untracked. Do NOT call `git checkout HEAD --` on these — HEAD has no version of them and the command would fatal.
   3. **Untracked file** (status `??`) outside `state/` and `logs/`: leave on disk, do not stage, log to `report.json → scrub.untracked_files_ignored[]`. They don't block `pull --rebase` (only modified tracked files do).
   4. **Deleted file** (status ` D` or `D `) outside allowlist: `git restore --staged <path>` then `git checkout HEAD -- <path>` to restore the file.

   Only after every unsafe path is handled does finish.py call `git add` on the allowlist and commit.

   This is aggressive — it *will* throw away Claude-authored edits to `.py` or test files. That is the desired behavior: Claude is not permitted to modify code, and any such edit is a bug to contain, not preserve. Newly-authored files survive on disk (as untracked) so a human can inspect what Claude tried to do; they just don't enter the repo.

**Failure modes:**
- **Schema fail** → exit 1 before touching trades. Marker IS deleted (no trades in flight; fast re-run safe). Report + partial state still committed so the failure is visible.
- **Execute exception mid-batch** → log, continue with remaining predictions, include in report. (Same as current behavior — `execute.py` already catches per-prediction errors.)
- **Push rejected after retry** → write report but exit 1 so operator sees push failure. Marker already deleted by step 6.

**CLI:**
```
python scripts/routine_finish.py
python scripts/routine_finish.py --dry-run   # skip execute.py and git push; log what would happen
```

### 5.3 `scripts/routine_schemas.py`

**Purpose:** Single source of truth for JSON contracts between Claude and Python.

Exposes `validate_predictions(obj) -> list[str]` and `validate_lessons(obj) -> list[str]` returning validation errors. Empty list = valid.

**Required prediction fields** (matches current `execute.execute_prediction` inputs):
- `market_id: str`
- `question: str`
- `p_model: float in [0.01, 0.99]`
- `p_market: float in [0.0, 1.0]`
- `side: "YES" | "NO"` (required even on skip; execute.py ignores side on skip)
- `skip_trade: bool`
- `skip_reason: str | null` (required if skip_trade else optional)
- `confidence: "VERY_LOW" | "LOW" | "MEDIUM" | "HIGH"` (required for calibration filter)
- `sources_used: int` (required for skip logic)
- `edge: float` (derived value, required — execute.py reads it downstream)
- `reasoning: object with the 6 subfields currently used`

**Required lesson fields:**
- `market_id: str`
- `date: str (YYYY-MM-DD)`
- `question: str`
- `predicted: float`
- `outcome: int in {0,1}`
- `loss: float`
- `category: str` (free-form, passed through)
- `lesson: str`

**Philosophy:** extra unknown keys are allowed (forward compat). Missing required keys or wrong types = hard reject.

### 5.4 `state/run/` directory

New ephemeral directory for per-run IO between start.py, Claude, and finish.py. All IO lives here — no `/tmp/` usage, no cross-namespace paths.

**Contents (all overwritten each run, committed so dashboard / local can inspect):**
- `status.json` — written by start.py (`INITIALIZING` → `READY` / `DISABLED` / `FAILED`)
- `markets.json` — scanner output (start.py → Claude)
- `pending_postmortems.json` — post-mortem stubs for Claude (start.py → Claude)
- `preds.json` — prediction array (Claude → finish.py)
- `lessons.json` — post-mortem lesson array (Claude → finish.py, optional)
- `report.json` — written by finish.py (outcomes + summary)

**Retention:** committed with `state/` at run end. `start.py`'s first action wipes the directory so stale files from a prior run can never be read as current. Overwritten every run. Not a log — just the current run's IO.

**Why not `/tmp/` for Claude's outputs:** `/tmp/` behaves differently across environments (macOS symlink quirks, restricted cloud containers, aggressive resets). Keeping IO in a single project-relative namespace eliminates that fragility and gives free auditability via git history.

## 6. Files changed

### 6.1 New files (4)

- `scripts/routine_start.py` (~220 lines)
- `scripts/routine_finish.py` (~260 lines)
- `scripts/routine_schemas.py` (~90 lines)
- `state/run/.gitkeep`

### 6.2 Modified files (3)

- `.claude/skills/polybot-run/CLOUD_PROMPT.md` — rewritten to ~35 lines
- `.claude/skills/polybot-run/SKILL.md` — rewritten to mirror CLOUD_PROMPT.md (same 3-step structure; local-dev specifics like the `check_kill_switch.sh` path retained)
- `CLAUDE.md` — add a "2026-04-21 — routine lockdown" section documenting the architecture

### 6.3 Files NOT touched (explicit)

- `execute.py`, `resolve.py`, `scanner.py`, `validate_risk.py`, `bankroll.py`
- `position_registry.py`, `do_not_trade.py`, `rotate_logs.py`
- `clients/*`, `dashboard/*`
- `scripts/calibration.py`, `scripts/notify.py`, `scripts/process_pending_actions.py`
- `scripts/postmortem_writer.py`, `scripts/reddit_fetch.py`, `scripts/rss_fetch.py`
- `scripts/cleanup_phantom_residuals.py`, `scripts/log_paths.py`
- Every existing test file
- `requirements.txt` (no new dependencies — stdlib + already-present `requests` only)

### 6.4 Files deleted (0)

Nothing is deleted. The change is additive + two prompts rewritten.

## 7. New tests

### 7.1 `tests/test_routine_start.py` (~14 tests)

- FIRST ACTION: wipes pre-existing `state/run/*.json` (place fake stale READY file, verify it's gone before any other work).
- Writes `INITIALIZING` status before any other step.
- Returns READY with expected counts under happy path (mocks Manifold / git).
- STOP file → DISABLED, exit 0, no scanner call.
- `POLYBOT_DISABLED=1` → DISABLED, exit 0.
- Missing `MANIFOLD_API_KEY` → FAILED, exit 1.
- Lock race lost (push fails) → DISABLED, exit 0, no scanner call. Verify the exact-one-commit reset: seed two unpushed developer commits before invoking, lose the race, confirm both developer commits are preserved and only the marker commit was dropped (HEAD^ == origin/master + 2 dev commits, not origin/master).
- `resolve.run_resolve` raises → FAILED with traceback, exit 1.
- `process_pending_actions.run` raises → FAILED.
- Scanner returns empty list → READY with `markets_count: 0`.
- Post-mortems present → copied to `state/run/pending_postmortems.json`; source `state/pending_postmortems.jsonl` left untouched (finish.py rewrites it).
- `--dry-run` exercises wiring without real push.
- Writes `state/run/status.json` atomically (temp-file + rename).
- Idempotent: running twice in a row without race produces the same result (modulo lock state).
- No pip install happens inside the Python process (verify no subprocess call to pip).

### 7.2 `tests/test_routine_finish.py` (~30 tests)

- Happy path: 3 preds in → 3 execute.execute_prediction calls → report written, marker deleted, commit pushed.
- Report does NOT contain `push_result` or `commit_sha` (dropped — written pre-push, committed pre-push).
- Missing `state/run/preds.json` → SCHEMA_FAIL, marker DELETED, no execute, report committed.
- Scrub (modified tracked): Claude-modified `execute.py` is restored to HEAD before commit (verify file matches HEAD content).
- Scrub (newly added staged): Claude-created `scripts/new_helper.py` that is `git add`ed — only unstaged; no `git checkout HEAD --` call attempted (would fatal since path doesn't exist in HEAD); file remains on disk as untracked.
- Scrub (deleted): Claude-deleted `README.md` — restored from HEAD before commit.
- Scrub (untracked): Claude-created untracked `notes.md` at repo root is logged to `report.scrub.untracked_files_ignored` and NOT deleted.
- Scrub never crashes the process: inject a pathological combination (modified + staged new + deleted + untracked all in one run) → finish.py still completes commit+push.
- Scrub: modification inside `state/` is kept (allowlist).
- Scrub: modification to `references/failure_log.md` is kept (allowlist).
- SCHEMA_FAIL path pushes marker deletion to origin: after SCHEMA_FAIL, inspect the fake remote (local bare repo fixture) and confirm the marker is gone on origin/master, not just local.
- Empty array in preds.json → report with `placed=0 blocked=0 skipped=0`, commit + push still happens, marker deleted.
- Pred missing required field → SCHEMA_FAIL, no execute called, marker deleted.
- Pred with wrong type (p_model as string) → SCHEMA_FAIL.
- Pred with extra unknown keys → accepted.
- `skip_trade=true` but no `skip_reason` → SCHEMA_FAIL.
- `skip_trade=true` with `skip_reason` → passes, execute.py handles.
- Lessons file present, all 3 match pending stubs → 3 failure rows appended, 0 stubs remain in pending_postmortems.jsonl.
- Lessons file has 2 of 3 stubs → 2 failure rows appended, 1 unprocessed stub preserved in pending_postmortems.jsonl.
- Lessons file has an orphan (market_id not in pending) → logged to report, not appended to failure_log, no crash.
- Lessons file absent → skipped cleanly, pending_postmortems.jsonl untouched.
- Lessons file malformed JSON → SCHEMA_FAIL, no postmortem writes, no execute.
- Commit allowlist: only `state/**` + `references/failure_log.md` staged (spy on `git diff --cached --name-only`).
- Staged file outside allowlist (e.g., `execute.py`) → unstaged before commit.
- `references/failure_log.md` modified by append_failure_row → included in commit.
- Push rejected once → retry with pull-rebase, succeeds.
- Push rejected twice → report with `push_failed=true`, exit 1, marker already deleted from step 6.
- `notify.send_summary_from_state` called before marker delete (order check).
- SCHEMA_FAIL path: `notify` called with anomaly title, marker deleted, exit 1, subsequent run can acquire lock immediately.

### 7.3 `tests/test_routine_schemas.py` (~10 tests)

- Valid prediction passes.
- Valid lesson passes.
- Each required field missing → single-item error list naming the field.
- `p_model=1.0` → error (must be < 0.99).
- `p_model=0.0` → error.
- `side="MAYBE"` → error.
- `confidence="LOW"` accepted (in enum).
- `outcome=2` → error (must be 0 or 1).
- Extra keys ignored.
- Valid empty predictions array → no errors.

### 7.4 Updated tests

None. No existing module signature changes.

## 8. Migration plan

Two-phase rollout so the first cloud run after merge is low-risk.

### Phase A — ship and observe

1. Implement `routine_schemas.py` + tests.
2. Implement `routine_start.py` + tests. Run locally with `--dry-run`.
3. Implement `routine_finish.py` + tests. Run locally with `--dry-run`.
4. Update `CLOUD_PROMPT.md` and `SKILL.md`.
5. Full local integration test:
   - Hand-populate `state/run/markets.json` with 2 fake markets.
   - Manually write `/tmp/polybot_preds.json` with 2 predictions (one skip, one real).
   - Run `routine_finish.py --dry-run`. Confirm outcomes match expectation.
6. Push to master.
7. Watch the next cloud run end-to-end (~6h cadence, next fire is within 6h of push).
8. Confirm: marker acquired + released, scanner ran, predictions logged, `state/` commit pushed, dashboard updates, notifications arrived.

### Phase B — cleanup (optional, after 7 days of green runs)

After a week of successful runs:
1. Remove the `log_prediction` call from `execute.py` if it turns out to be fully redundant (currently kept as a belt-and-suspenders backstop; `routine_finish.py` doesn't duplicate it because `execute.execute_prediction` still calls it — no change needed).
2. Consider removing the `do_not_trade` regex backstop from `execute.py` if the new explicit data contract makes it dead code. (Decision deferred — leave in place for now; zero cost.)

Phase B is explicitly optional. We don't need it for the redesign to work.

### Rollback

- One commit bundle: `git revert <merge-commit>` puts the old prompt + no new scripts back in place.
- State on disk (`state/run/`) is ignored by the old code path, so leftover files don't break anything.
- Zero-downtime rollback: after revert, the very next scheduled routine works as before.

## 9. Risks and mitigations

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Bug in `routine_start.py` skips a step the old prompt handled | Low (wrappers only call existing, tested modules) | Medium (one bad cloud run) | Per-step calls mirror existing CLI invocations 1:1. Tests exercise each step. |
| Schema too strict → good preds rejected | Low | High (whole run wasted) | Extra-keys allowed, only missing required fields fail. Validated against 7 recent real predictions from `state/2026-04/predictions.jsonl` before merge. |
| Cloud runtime differences (shell, git auth, env) | Low | Medium | Same env as today. No new commands. Per-step logging in start/finish so cloud transcript shows the failure point. |
| Routine_finish crashes after execute.py but before commit | Medium | Medium (trades placed but state not committed; next run rediscovers them via `resolve.py`) | Finish.py writes partial state on every step. Commit happens even if post-execute steps fail. `resolve.py` on the next run reconciles. |
| Claude writes to a different path than `state/run/preds.json` | Low | High (whole run fails as SCHEMA_FAIL) | Path is hardcoded in the prompt. `state/run/` keeps IO encapsulated in one namespace — Claude never writes to `/tmp/` (avoids cross-environment `/tmp/` quirks). Missing file = SCHEMA_FAIL with clear message + marker released so retry is immediate. |
| Concurrency lock edge cases | Low | Medium (double-run possible) | Lock mechanism unchanged from today — same race-window semantics. |
| `state/run/` commits noise up the git log | Certain | Low | Accept the noise. Provides useful audit trail. |
| Routine transcript becomes too terse to debug | Medium | Low | Both scripts print per-step progress to stdout. Report.json is committed for post-hoc inspection. |
| Forgot to copy some instruction from old prompt | Medium | Varies | Line-by-line audit of old `CLOUD_PROMPT.md` against new design, checklist in the implementation plan. |

## 10. Observability

- `state/run/status.json` and `state/run/report.json` — every run leaves an auditable record.
- ntfy notifications on SCHEMA_FAIL (new, low-volume — only on genuine hard failures).
- Dashboard unchanged; reads from `state/` as today.
- `references/failure_log.md` unchanged.

## 11. Open questions

1. Should `routine_finish.py` fail hard (exit 1) if `notify.send_summary_from_state` returns False? **Decision:** no — notification failure must never take down the trading loop. Same policy as current `notify.py`.
2. Should `routine_start.py` call `scanner.run_scan` inside the lock-holding path, or before? **Decision:** inside. Matches current order and ensures scanner output reflects post-resolve state.
3. Should Claude's Step 2 be free to call `WebFetch`, `reddit_fetch`, `rss_fetch`? **Decision:** yes, unchanged. The lockdown is about state mutation, not about research.

## 12. Acceptance criteria

- [ ] All 203 existing tests pass (unmodified).
- [ ] ≥54 new tests pass (start.py ~14 + finish.py ~30 + schemas ~10).
- [ ] One successful cloud routine run post-merge (predictions logged, trades executed per risk gates, state committed, notifications sent).
- [ ] Dashboard reflects the post-run state (no phantom trades).
- [ ] `CLOUD_PROMPT.md` ≤ 40 lines of English (excluding code blocks).
- [ ] `SKILL.md` ≤ 50 lines.

---

## Appendix A — Old prompt step → new location

| Old prompt step | New location | Notes |
|---|---|---|
| ABSOLUTE RULE 1-7 | `routine_finish.py` commit filter + architectural removal of the deviation surface | Rules enforced structurally |
| 0.1 Kill switch | `routine_start.py` step 2 | Same semantics |
| 0.2 Install deps | Cloud prompt step 0 (bash) | Moved out of Python runtime — safer |
| 0.3 Env check | `routine_start.py` step 3 | Same |
| 0.4 Git identity | `routine_start.py` step 4 | Same |
| 0.5 Concurrency lock | `routine_start.py` step 5 | Same mechanism, Python-driven |
| (new) Wipe state/run/ | `routine_start.py` step 1 (FIRST) | Prevents stale status.json from being mistaken as fresh |
| 1.1 Read failure_log.md | Claude step 2 (reasoning context) | Claude still reads it before predicting |
| 1.2 Read performance.md | Claude step 2 | Same |
| 1.3 Read active_positions.json | Scanner already filters these; Claude doesn't need this read | Removed from Claude's job |
| 1.4 Process post-mortems | Split: `routine_start.py` loads → Claude writes lesson prose → `routine_finish.py` appends | Data-only contract |
| 1.5 Process pending actions | `routine_start.py` step 7 | Unchanged invocation |
| 2 Scan | `routine_start.py` step 8 | Unchanged invocation |
| 3 Gather | Claude step 2 | Unchanged |
| 4 Reason & Predict | Claude step 2 | Unchanged |
| 4.5 Add to do_not_trade | `execute.py` backstop already exists; Claude instruction removed from prompt | Belt-and-suspenders retained in execute.py |
| 4.6 Don't call log_prediction() | Removed from prompt — `execute.py` already does this | Documented in CLAUDE.md |
| 5 Execute | `routine_finish.py` step 4 | Uses `execute.execute_prediction` as library call |
| 5.5 Resolve | `routine_start.py` step 6 | Moved to start so scanner sees post-resolve state |
| 6.1 Send notifications | `routine_finish.py` step 5 | Order enforced |
| 6.2 Release marker | `routine_finish.py` step 6 | After notifications |
| 6.3 Commit state | `routine_finish.py` step 8 | Strict allowlist: `state/**` + `references/failure_log.md` |
| 6.4 Push | `routine_finish.py` step 8 | One retry on rejection |
| 7 Report | `routine_finish.py` step 7 + Claude step 3 | Python writes report.json; Claude displays |

## Appendix B — Review fixes

**Round 1 — first draft review:** Six issues, all addressed inline above:

1. **Commit allowlist missed `references/failure_log.md`.** `append_failure_row` mutates it; strict `git add state/` would leave the repo dirty and block future `pull --rebase`. Fixed: allowlist is now `state/**` + `references/failure_log.md`.
2. **`clear_pending()` dropped unprocessed post-mortems.** If Claude fed 3 stubs and returned 2 lessons, the 3rd was lost. Fixed: finish.py rewrites `pending_postmortems.jsonl` keeping only unmatched stubs (correlation by `market_id`).
3. **Exit-code vs status.json contradiction.** Clarified: non-zero exit aborts immediately (catastrophic pre-status crash); exit 0 requires reading status.json for the semantic signal. `start.py` wipes `state/run/` as its first action so stale READY files can't leak.
4. **Lock held 2h on SCHEMA_FAIL.** No trades in flight means no collision risk; fast re-run should be possible. Fixed: marker is deleted even on SCHEMA_FAIL. Partial state + report still committed.
5. **/tmp/ fragility for Claude's outputs.** Moved to `state/run/preds.json` + `state/run/lessons.json`. Single namespace for all run IO, free audit trail.
6. **pip install from inside a running Python process.** Mutating library environment of the current interpreter risks `sys.modules` desync. Fixed: pip install becomes a Bash step 0 in the cloud prompt, before any Python process starts.

**Round 2 — second-pass review:** Four more issues, all addressed inline:

7. **Prompt omitted `failure_log.md` and `performance.md` reads** (Appendix A promised them; §4.1 didn't instruct them). Caused AI amnesia — Claude would trade without historical calibration context. Fixed: §4.1 step 2 now explicitly instructs both reads.
8. **Unstaging alone bricked the repo.** A Claude-modified `.py` file, unstaged but not restored, leaves working tree dirty and makes the next `pull --rebase` abort, halting the loop until human intervention. Fixed: §5.2.8 scrubs both index and working tree for tracked modified files. (Further refined in Round 3 — see below.)
9. **Lock-race loser left an orphan commit on the local branch.** `git commit` then push rejected would stack dead marker commits on the laptop over time. Fixed: §5.1.5 now cleans up on race loss. (Further refined in Round 3 — see below.)
10. **`push_result` paradox in committed report.** Report was committed before push, so its `push_result: "pushed"` claim could not be honest. Fixed: `push_result` and `commit_sha` dropped from the committed report entirely. Both are printed to stdout and surfaced in Claude's step-3 summary; canonical source is `git log origin/master`.

**Round 3 — third-pass review:** Three distributed/git edge cases, all addressed inline:

11. **SCHEMA_FAIL released marker locally but never pushed.** Remote still saw marker → next cloud instance aborted for 2h TTL because of a hallucinated JSON key. Fixed: §5.2.2 now runs the full commit+push subroutine (extracted as `_commit_and_push` helper, shared between happy and SCHEMA_FAIL paths) before exit 1.
12. **`git reset --hard origin/master` would nuke developer's legitimate unpushed commits** on laptop invocations. Fixed: §5.1.5 uses `git reset --hard HEAD~1` — drops exactly one commit (the marker we just made), preserves any developer work replayed by pull-rebase.
13. **Scrub would crash on newly-authored staged files.** `git checkout HEAD -- new_file.py` fatal-exits because path doesn't exist in HEAD, killing finish.py before commit/push/unlock. Fixed: §5.2.8 scrub is now status-driven via `git status --porcelain -z` with four explicit classes (modified tracked / newly added / untracked / deleted); newly-added staged files are unstaged only, never checkout'd. New test: pathological combination never crashes finish.py.

## Appendix C — Example state/run/status.json

```json
{
  "state": "READY",
  "run_start": "2026-04-21T00:14Z",
  "markets_count": 6,
  "postmortems_count": 1,
  "resolve_summary": {"newly_resolved": 0, "still_open": 4, "skipped": 0},
  "pending_actions_summary": {"processed": 0, "skipped": 0}
}
```

## Appendix D — Example state/run/report.json

```json
{
  "state": "COMPLETED",
  "run_start": "2026-04-21T00:14Z",
  "run_finish": "2026-04-21T00:23Z",
  "schema_valid": true,
  "predictions_processed": 6,
  "postmortems": {
    "stubs_pending_at_start": 3,
    "lessons_received": 2,
    "lessons_matched": 2,
    "lessons_orphaned": 0,
    "stubs_remaining_after": 1
  },
  "outcomes": {"PLACED": 2, "BLOCKED": 1, "SKIPPED": 3},
  "bankroll": 1327.45,
  "open_positions": 3,
  "exposure_pct": 14.2,
  "notifications": {"summary": "sent", "daily": "already_sent_today"},
  "commit_allowlist_enforced": true,
  "scrub": {"restored_files": [], "untracked_files_ignored": []}
}
```

**Fields deliberately absent:** `commit_sha` and `push_result`. Both describe events that occur *after* this report is written (and committed). Reporting them here would either lie (if push fails) or require amending the committed report (which defeats the purpose of putting the report in the same commit). Both values are printed to stdout and shown in Claude's step-3 summary; the canonical source for push status is `git log origin/master`.

### SCHEMA_FAIL example

```json
{
  "state": "SCHEMA_FAIL",
  "run_start": "2026-04-21T00:14Z",
  "run_finish": "2026-04-21T00:19Z",
  "errors": [
    "preds.json[2]: missing required field 'edge'",
    "preds.json[4]: p_model=1.05 out of [0.01, 0.99]"
  ],
  "execute_ran": false,
  "marker_released": true,
  "notifications": {"anomaly": "sent"}
}
```
