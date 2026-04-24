# PolyBot v2 — Project Context

AI-powered prediction market trading bot. Claude produces research + probability predictions as JSON; deterministic Python handles everything else (scanning, risk gates, execution, logging, state commits, notifications, lock management).

## Architecture (as of 2026-04-21 routine lockdown)

**Strict split of responsibilities:**
- **Claude (in the cloud routine or local SKILL.md)** — reads `state/run/markets.json` + `state/run/pending_postmortems.json` + historical context (`references/failure_log.md`, `state/performance.md`), researches the web (WebFetch / Reddit / RSS), outputs `state/run/preds.json` (predictions) and optionally `state/run/lessons.json` (post-mortem lesson prose). **Never touches state files. Never calls state-mutating functions.**
- **Python wrappers (`scripts/routine_start.py` → Claude → `scripts/routine_finish.py`)** — lock acquisition, resolve settled markets, process pending actions, scan, schema-validate Claude's output, execute predictions, send notifications, commit state, push, release lock.

**Loop (every 6h, cloud routine):**
1. `pip install -q -r requirements.txt` (bash)
2. `python scripts/routine_start.py` — setup + writes `state/run/status.json` (INITIALIZING → READY / DISABLED / FAILED)
3. Claude reads working data, produces prediction/lesson JSON
4. `python scripts/routine_finish.py` — validate, execute, notify, commit, push, unlock

**Platforms:** Manifold Markets live (paper trading, Thailand-friendly). Polymarket stubbed for future migration via `PredictionMarketClient` ABC.

## Key files

### Routine wrappers (2026-04-21 lockdown — the new entry points)
- [scripts/routine_start.py](scripts/routine_start.py) — setup wrapper. Wipes `state/run/`, checks kill switch + `MANIFOLD_API_KEY`, configures git identity, acquires concurrency lock (git marker + push, with **`HEAD~1` surgical reset** on race loss preserving developer commits), runs resolve + process_pending + scan + load-postmortems, writes `state/run/status.json` (READY/DISABLED/FAILED), `state/run/markets.json`, `state/run/pending_postmortems.json`. Supports `--dry-run`.
- [scripts/routine_finish.py](scripts/routine_finish.py) — consumer wrapper. Reads Claude's `state/run/preds.json` (required) + `state/run/lessons.json` (optional), schema-validates, runs correlation-based post-mortem processor (preserves unmatched stubs), calls `execute.execute_prediction()` per prediction, sends notifications (summary → daily → marker delete, order enforced), scrubs working tree (status-porcelain-driven, handles modified/new/deleted/untracked/rename cleanly, iterates up to 4 passes), commits allowlist (`state/**` + `references/failure_log.md`), pushes with one rebase-retry (`--autostash`). SCHEMA_FAIL path still commits+pushes marker deletion so remote never deadlocks. Supports `--dry-run` — skips scrub, execute, push.
- [scripts/routine_schemas.py](scripts/routine_schemas.py) — `validate_predictions()` + `validate_lessons()`. Rejects missing/wrong-typed required fields; permissive on unknown keys.

### Pipeline modules (untouched by the lockdown)
- [scanner.py](scanner.py) — fetches Manifold markets, filters held positions **and `do_not_trade` blocked IDs**, supports `--top N --json`
- [execute.py](execute.py) — gates: STOP file → already-held → cooldown (24h) → slippage (2pp) → risk check → limit order → exposure update. Backstop-adds structural skip reasons to `do_not_trade.json`. As of `8827475` enriches prediction with `close_time` before logging.
- [resolve.py](resolve.py) — fetches outcomes, queues post-mortems only when side wrong AND |delta| > 0.20. (Exposure decrement lives in `remove_position` now.)
- [validate_risk.py](validate_risk.py) — Kelly criterion + risk gates. Locked down by `tests/test_validate_risk.py`; only a human-reviewed commit with updated tests may change it. (On 2026-04-17 the first cloud routine discovered a real NO-side EV/Kelly bug and patched it live; correctness confirmed, regression tests added, cloud prompt now forbids any `.py` edits.)
- [bankroll.py](bankroll.py) — replaces v1 portfolio.json
- [position_registry.py](position_registry.py) — atomic writes (temp+rename), 24h cooldown after close. `remove_position` decrements `current_exposure`.
- [do_not_trade.py](do_not_trade.py) — persistent structural-skip list (`state/do_not_trade.json`) with auto-expiry + regex classifier for `is_structural_reason()`.
- [rotate_logs.py](rotate_logs.py) — monthly gzip archiving
- [clients/](clients/) — `base.py` (ABC), `manifold.py` (live, includes `sell_shares` + `get_filled_bets`), `polymarket.py` (stub), `factory.py` (env-based)
- [scripts/calibration.py](scripts/calibration.py) — JSONL v2 schema, Brier scoring, cross-month aggregation
- [scripts/log_paths.py](scripts/log_paths.py) — centralized path resolution
- [scripts/notify.py](scripts/notify.py) — ntfy.sh push. As of `8827475` `send_summary_from_state()` scopes to THIS run (reads `state/run_in_progress.marker` timestamp) instead of per-UTC-day.
- [scripts/reddit_fetch.py](scripts/reddit_fetch.py), [scripts/rss_fetch.py](scripts/rss_fetch.py) — raw data CLIs (Claude consumes). RSS uses stdlib only (no feedparser).
- [scripts/cleanup_phantom_residuals.py](scripts/cleanup_phantom_residuals.py) — reconciles Manifold holdings vs local `active_positions.json`; dry-run by default, `--execute` sells orphans
- [scripts/process_pending_actions.py](scripts/process_pending_actions.py) — the ONLY allowed close path. Uses `sell_shares()` exclusively, refuses markets not in `active_positions.json`. Called by `routine_start.py`.
- [scripts/postmortem_writer.py](scripts/postmortem_writer.py) — `load_pending()` + `append_failure_row()`. NOTE: `clear_pending()` still exists but is no longer called by the routine — `routine_finish.process_lessons()` does correlation-based rewrite instead.
- [dashboard/](dashboard/) — FastAPI + HTMX at 127.0.0.1:8080, Stop/Resume/ForceScan/Close, ETag caching. As of `8827475` `get_all_predictions()` joins each prediction to its execute.py trade attempts and surfaces `exec_status` (PLACED/BLOCKED/SKIPPED) + `exec_reason`.
- [run_dashboard.py](run_dashboard.py) — dashboard launcher (with uvicorn `reload=True` for dev ergonomics).
- `.claude/skills/polybot-run/SKILL.md` — local 3-step orchestration prompt (mirror of cloud)
- `.claude/skills/polybot-run/CLOUD_PROMPT.md` — cloud routine prompt. **Shrank from 289 → 95 lines on 2026-04-21** because all lifecycle is now in the two wrapper scripts.

### Per-run IO directory (new in 2026-04-21)
- `state/run/status.json` — written by start.py: `INITIALIZING → READY / DISABLED / FAILED`. Claude reads this first.
- `state/run/markets.json` — scanner output, consumed by Claude.
- `state/run/pending_postmortems.json` — post-mortem stubs for Claude to process.
- `state/run/preds.json` — Claude's prediction array. Consumed by finish.py.
- `state/run/lessons.json` — Claude's post-mortem lesson prose. Optional.
- `state/run/report.json` — finish.py's final summary. Contains outcomes, bankroll, notifications, scrub details. **Deliberately does NOT contain `push_result` or `commit_sha`** (written pre-push, would lie).

## Specs & plans

- [docs/superpowers/specs/2026-04-17-polybot-v2-design.md](docs/superpowers/specs/2026-04-17-polybot-v2-design.md) — original 16-section design (792 lines)
- [docs/superpowers/plans/2026-04-17-polybot-v2-implementation.md](docs/superpowers/plans/2026-04-17-polybot-v2-implementation.md) — original 4,706-line plan, 8 phases TDD
- [docs/superpowers/specs/2026-04-21-routine-lockdown.md](docs/superpowers/specs/2026-04-21-routine-lockdown.md) — routine lockdown spec (594 lines, 3 review rounds)
- [docs/superpowers/plans/2026-04-21-routine-lockdown-implementation.md](docs/superpowers/plans/2026-04-21-routine-lockdown-implementation.md) — routine lockdown TDD plan (2710 lines, 20 tasks)

## Status

**master HEAD:** `8827475` (2026-04-21). Routine lockdown merged (commit `5b007f8`) + dashboard/notify follow-ups (commit `8827475`).

**Tests:** 270 passing. Breakdown:
- 203 pre-existing (bot pipeline, dashboard, clients, calibration, etc.)
- 19 in `tests/test_routine_schemas.py`
- 14 in `tests/test_routine_start.py`
- 34 in `tests/test_routine_finish.py`

**Cloud routine:** runs every 6h. First post-lockdown run is the next scheduled fire after `5b007f8` landed.

**⚠ PAPER_TESTING PINS — revert ALL before real-money migration:**
- **Original real-money design:** `max_concurrent = 15`, `max_exposure_pct = 0.50`. Both bumped together for paper-testing only.
- `BANKROLL["max_concurrent"] = 20` in `scripts/validate_risk.py` (was 15). Raised 2026-04-24 for wider paper-testing diversification.
- `BANKROLL["max_exposure_pct"] = 1.00` in `scripts/validate_risk.py`. Bump history: 0.50 → 0.75 (2026-04-19, fill 15 slots × 5%) → 1.00 (2026-04-24, fill 20 slots × 5%).
- Per-position cap (0.05) and drawdown cap (0.08) stay at real-money values — never relax those.
- Tests `test_exposure_cap_is_pinned_at_paper_testing_value` and `test_max_concurrent_is_pinned_at_paper_testing_value` fail loudly if these change silently.
- **Real-money revert checklist:** flip both numbers in `validate_risk.py` BANKROLL dict, update both pinned tests in `tests/test_validate_risk.py`, update this section.

**Deferred (low priority):** STOP file CWD-relative path; MKT resolution Brier scoring (cascading edge case); `scripts/postmortem_writer.clear_pending()` is dead code from the routine perspective but kept for now.

## 2026-04-20 — prediction logging moved out of Claude's hands

**Trigger:** 00:26Z cloud run placed M$55.25 on `l5ttgczEut` (gas NO) but never wrote a `predictions.jsonl` row for it. 4 of 6 predictions from that run were missing — calibration would have been silently blind when gas resolves. Same deviation pattern as the close-bug: CLOUD_PROMPT.md instructed Claude to call `log_prediction()` itself after each prediction, and Claude in the cloud stopped after the first one.

**Fix:**
- [execute.py](execute.py) now calls `log_prediction(prediction)` at the top of `execute_prediction()` — runs deterministically in every code path (SKIPPED / BLOCKED / PLACED). `log_prediction` is idempotent (dedups on open market_id), so upstream calls are safe.
- 4 backfilled rows in `state/2026-04/predictions.jsonl`: `l5ttgczEut` reconstructed with accurate p_model=0.025 from trade row (will count for Brier); 3 Bitcoin SKIPPED stubs marked `confidence=VERY_LOW` so calibration excludes them (p_model unrecoverable).
- 4 new regression tests in [tests/test_execute.py](tests/test_execute.py) — one per code path plus an idempotency test guarding against double-log.
- [CLOUD_PROMPT.md](.claude/skills/polybot-run/CLOUD_PROMPT.md) + [SKILL.md](.claude/skills/polybot-run/SKILL.md) now say explicitly: **do not call `log_prediction()` yourself**, execute.py handles it.
- Tests: 203 passing (was 199).

## 2026-04-19/20 — close-bug termination (commit `cfcfa86`)

**Trigger:** 2026-04-19 12:34Z cloud run re-opened 5 long-dated YES positions (~M$275 total: Andrew Tate verdict, Iran regime 2026, AI 2028, Anthropic, Starmer) by interpreting stale `close_position` rows in `pending_actions.jsonl` as `place_order(YES, ...)` buys. Exact same mechanism as 2026-04-18. Root cause: CLOUD_PROMPT.md contained *inline Python* showing Claude how to close a position — prompts are suggestions, not guarantees, and Claude in the cloud deviated both times.

**Fix (shipped `cfcfa86`):**
- New deterministic script [scripts/process_pending_actions.py](scripts/process_pending_actions.py) — the ONLY allowed close path. Calls `sell_shares()` exclusively; refuses markets not in `active_positions.json` (`SKIP_NOT_HELD`); leaves `SELL_FAILED` actions in the queue for retry; writes `MANUAL_CLOSE` trade rows + decrements exposure + fires `notify_closed` atomically.
- New regression test [tests/test_process_pending_actions.py](tests/test_process_pending_actions.py) — 7 tests, SpyClient pattern that raises `AssertionError` if `place_order` is ever called during a close flow. Test `test_close_for_unheld_market_skips_never_trades` is the specific guardrail for the 2026-04-19 incident surface.
- Both [CLOUD_PROMPT.md](.claude/skills/polybot-run/CLOUD_PROMPT.md) and [SKILL.md](.claude/skills/polybot-run/SKILL.md) now have their inline-Python close blocks replaced with a single `python scripts/process_pending_actions.py` invocation.
- Two new ABSOLUTE RULES in CLOUD_PROMPT.md: (#6) never close via `place_order(opposite_side)`; (#7) never author `MANUAL_CLOSE` rows in `trades.jsonl` by hand.
- Tests: 199 passing. Live smoke test clean ("No pending actions"). Pushed to master; next cloud run (~18:24Z 2026-04-19) used the locked-down script.

**Memory seeded:** `~/.claude/projects/.../memory/project_close_logic_in_scripts.md` — rule: any irreversible trade action (close, liquidate, emergency exit) must be a Python script. Claude's role is to invoke, never to author the trade call. Used by future sessions reviewing CLOUD_PROMPT.md/SKILL.md changes.

**Residuals (user's choice, not acted on):** 5 hallucinated YES positions (~M$275) from the 12:34Z run remain on Manifold. Options: leave as lottery tickets, close via UI, or `python scripts/cleanup_phantom_residuals.py --execute`. Bankroll healthy (M$1327.45 net worth) so no forced action. `state/bankroll.json` not resynced — decided against it since manual trading isn't the pattern.

## 2026-04-18/19 incident — post-mortem fixes shipped

**What went wrong (2026-04-18):** Two cloud routines (a "killed" UI run + a manually-triggered retry) both executed `pending_actions.jsonl` concurrently, double-closing ~5 positions by buying the opposite side. AMM price drift between entry and close left ~M$322 of phantom/residual shares on Manifold that local state no longer tracked.

**Root causes found + fixed (commits `50568c2` → `e0e54ba`):**

1. **Wrong close mechanism.** Positions were being closed by buying the opposite outcome. At a different AMM price than entry, this leaks residual shares.
   **Fix:** Added `sell_shares(market_id, side)` to [clients/base.py](clients/base.py) + [clients/manifold.py](clients/manifold.py) (calls `POST /v0/market/{id}/sell`). [.claude/skills/polybot-run/CLOUD_PROMPT.md](.claude/skills/polybot-run/CLOUD_PROMPT.md) + `SKILL.md` both updated to use it for manual closes.

2. **No concurrency lock between cloud runs.** Fresh clone per run, so no filesystem-based lock works.
   **Fix:** Git-committed marker file `state/run_in_progress.marker` with 2h TTL. Step 0.5 of [CLOUD_PROMPT.md](.claude/skills/polybot-run/CLOUD_PROMPT.md) pulls → checks marker age → commits + pushes marker → exits cleanly if the push races and loses. Step 6 deletes the marker at the end.

3. **`remove_position` didn't decrement `current_exposure`.** Manual closes leaked exposure, slowly starving the 50%-of-bankroll cap.
   **Fix:** [position_registry.py](position_registry.py) `remove_position` now calls `bankroll.save_state` to decrement. [resolve.py](resolve.py) had its now-duplicate decrement removed.

4. **RSS broken on cloud.** `feedparser` depends on `sgmllib3k` which isn't on PyPI in the cloud env.
   **Fix:** [scripts/rss_fetch.py](scripts/rss_fetch.py) rewritten stdlib-only (`xml.etree.ElementTree` + `email.utils.parsedate_to_datetime`), handles RSS 2.0 + Atom. `feedparser==6.0.11` removed from `requirements.txt`.

5. **Structural skips didn't persist across runs.** Mayweather-vs-Tyson was skipped on 2026-04-18T00:13 ("fight postponed, resolves N/A") but re-traded at 12:32 because the next run had no memory of the decision.
   **Fix:** New module [do_not_trade.py](do_not_trade.py) with `state/do_not_trade.json` backing file. Persists only **structural** skips (postponed/cancelled/N/A/ambiguous/resolves MKT) via regex classifier; epistemic skips ("low confidence", "edge too small") still re-research next cycle. Auto-expires entries past their `until` date. Two-layer defense:
     - [scanner.py](scanner.py) filters blocked IDs before ranking (never reaches Claude)
     - [execute.py](execute.py) backstop auto-adds structural skip reasons even if Claude forgets to call `do_not_trade.add()`
   - [CLOUD_PROMPT.md](.claude/skills/polybot-run/CLOUD_PROMPT.md) step 4 instructs Claude to call `do_not_trade.add()` explicitly when authoring structural skips.

6. **Phantom position cleanup.** Built [scripts/cleanup_phantom_residuals.py](scripts/cleanup_phantom_residuals.py) to reconcile Manifold-held shares vs local `active_positions.json` via `get_filled_bets`. Dry-run / `--execute` modes. Recovered ~M$320 from 5 markets; matched-pair residuals left to auto-redeem at close (they're free money at resolution).

7. **Bankroll resync.** `state/bankroll.json` manually set to M$1105 to match real Manifold net worth after cleanup. No auto-reconciliation with Manifold balance — explicitly decided against (YAGNI; manual trading is not the user's pattern, emergency hatches already exist).

**Seeded for cleanup:**
- `state/do_not_trade.json` has Mayweather (`8R52Cn0nAq`) blocked until 2026-05-15
- `state/pending_actions.jsonl` has the Mayweather close queued for the next cloud run

**New test coverage added in this window:**
- `test_clients_manifold.py` (+6 for sell_shares + get_filled_bets)
- `test_clients_polymarket.py` (+2 NotImplementedError)
- `test_cleanup_phantom_residuals.py` (5 new)
- `test_position_registry.py` (+3 for exposure decrement)
- `test_rss_fetch_cli.py` (rewritten, 7 tests)
- `test_do_not_trade.py` (24 new)
- `test_scanner.py` (+1 for do_not_trade filter)
- `test_execute.py` (+2 for structural vs epistemic backstop)

**Decisions explicitly declined (user said "do nothing"):**
- Tiered edge floor for tail markets (95%+ probability). Current flat 4% edge floor stays.
- Auto-reconciliation of manual Manifold activity. `cleanup_phantom_residuals.py` is the escape hatch.

## 2026-04-19 — resolve wiring + exposure cap + dashboard filter

**Diagnosed while investigating pinned-near-50% exposure.** Three bugs, one commit bundle (`d6257dc`) + a calibration follow-up (`894414c`).

1. **Resolve step was never invoked.** CLOUD_PROMPT.md had scan→predict→execute→commit but no resolve call anywhere. Positions that settled on Manifold stayed as phantom entries in `active_positions.json` forever, eating exposure budget. Hawks vs Knicks (`s5ELgZt8cA`) won at 01:01Z on 2026-04-19 but still occupied M$52 of exposure at the 06:16Z run. **Fix:** Added Step 5.5 to both `CLOUD_PROMPT.md` and `SKILL.md` running `python resolve.py` before the state commit. Catch-up run cleared the Hawks position and populated `performance.md` with first Brier data.

2. **Exposure cap raised 0.50 → 0.75 for paper testing.** 15 positions × 5% per-position cap = 75% worst-case, so the old 50% cap meant the bot could never fill its 15 slots. Added `BANKROLL["max_exposure_pct"]` config key with `PAPER_TESTING: revert to 0.50 before real-money migration` comment. `test_exposure_cap_is_pinned_at_paper_testing_value` locks in the value. Per-position (0.05) and drawdown (0.08) unchanged — those stay at real-money values.

3. **Dashboard "Closed Trades" overcounted.** `get_closed_trades()` in `dashboard/data_loader.py` returned every resolved prediction, including SKIPPED and BLOCKED ones + duplicates from same-market re-predictions. Bitcoin $78K appeared as a closed trade despite never reaching execute.py. **Fix:** filter now requires `outcome set AND not skip_trade AND market_id has a PLACED row in trades.jsonl`.

4. **Calibration expanded (follow-up `894414c`).** `compute_metrics()` previously excluded every `skip_trade=true` prediction from Brier, throwing away valid signal. Now includes them iff `confidence != VERY_LOW` — Claude's own flag for "this p_model is a guess". Live metrics jumped from 2 samples to 4 (resolved_count: 2→4, win_rate: 50%→75%).

**Decisions declined (user said "hold off"):**
- Restoring 50% cap after April-30 markets resolve. Revisit once calibration ≥30 samples.

## 2026-04-21 — routine lockdown (merge `5b007f8`) + dashboard/notify follow-ups (`8827475`)

### Why
Every cloud routine 2026-04-17 → 2026-04-20 traced its incident to Claude-in-cloud deviating from a multi-step prompt while handling lifecycle/plumbing work. After four rounds of incremental prompt hardening and regex backstops, the meta-fix: **move every non-reasoning step into deterministic Python. Claude produces JSON; Python does everything else.**

### What shipped
Two wrapper scripts + one validator. The 289-line `CLOUD_PROMPT.md` shrank to 95 lines with just three steps. All existing modules untouched.

**The contract Claude must follow:**
- Input: `state/run/status.json`, `state/run/markets.json`, `state/run/pending_postmortems.json`, `references/failure_log.md`, `state/performance.md`
- Output: `state/run/preds.json` (required), `state/run/lessons.json` (optional)
- Claude never calls state-mutating Python functions. Never edits `.py` / tests / config. Scrub in finish.py restores any disallowed change before commit.

### Critical safety invariants (encoded in tests, not just prose)
1. **SCHEMA_FAIL still pushes** — a malformed prediction JSON doesn't deadlock the lock for 2h. `routine_finish._handle_schema_fail` calls the same `commit_and_push` helper the happy path uses, so marker deletion reaches origin either way. Test: `test_missing_preds_file_triggers_schema_fail_and_releases_marker_on_origin`.
2. **Lock-race preserves dev commits** — if the concurrency-lock push loses the race, we run `git reset --hard HEAD~1` (surgical) rather than `origin/master` (bulk). Developer's unpushed commits on the laptop survive. Test: `test_lock_race_loss_discards_only_marker_commit` seeds two dev commits and verifies both exist after race loss.
3. **Lock commit uses pathspec** — `git commit -- state/run_in_progress.marker` so unrelated staged files don't get swept into the lock commit (which would then be deleted by the HEAD~1 reset). Test: `test_lock_commit_does_not_sweep_staged_files`.
4. **Scrub never crashes** — status-porcelain-driven, handles modified/newly-added/deleted/untracked/rename with 4-pass iteration. Newly-added files get unstaged only (never `git checkout HEAD --`, which would fatal). Test: `test_scrub_pathological_combination_never_crashes`.
5. **Unprocessed post-mortems survive** — `process_lessons` correlates lessons to stubs by `market_id` and rewrites `pending_postmortems.jsonl` keeping only unprocessed stubs. Orphan lessons (hallucinated market_ids) are logged, not appended to failure_log. Test: `test_partial_match_preserves_unprocessed`.
6. **Report never lies** — `state/run/report.json` is written and committed before the push, so it deliberately omits `push_result` and `commit_sha`. Canonical truth: `git log origin/master`. Test: assertion in `test_happy_path_runs_execute_per_prediction_then_notifies_then_deletes_marker`.
7. **`--dry-run` exists and actually works** — skips scrub, execute, push. Tests on both wrappers.
8. **Dirty local trees don't brick pull-rebase** — `--autostash` on both `acquire_lock` pull and `commit_and_push` retry pull.

### Dashboard + notify follow-ups (`8827475`)
Four independent improvements shipped alongside the lockdown:
- Dashboard's `get_all_predictions()` joins to `trades.jsonl` by market_id, surfacing `exec_status` (PLACED/BLOCKED/SKIPPED) + `exec_reason` per prediction. PLACED wins over later statuses; 12h window bounds retries.
- `execute.py` attaches `close_time` to each prediction before logging (best-effort; dashboard/calibration can show resolution dates without re-hitting Manifold).
- `run_dashboard.py` uses uvicorn `reload=True` for dev ergonomics (laptop-only, no production impact).
- `scripts/notify.py` `send_summary_from_state()` scopes the digest to THIS run (reads marker timestamp) instead of per-UTC-day, falling back to UTC day when marker is absent (manual CLI invocation).

### Files NOT touched by the lockdown
`execute.py` got the `close_time` enrichment; `scripts/notify.py` got per-run scoping; both via follow-up commit `8827475`. Otherwise unchanged: `resolve.py`, `scanner.py`, `validate_risk.py`, `position_registry.py`, `bankroll.py`, `do_not_trade.py`, `clients/*`, `scripts/calibration.py`, `scripts/process_pending_actions.py`, `scripts/postmortem_writer.py`, and every pre-existing test. All 203 prior tests still pass.

### How to roll back if the next cloud run goes sideways
```bash
git revert 5b007f8   # undo the lockdown merge
git push origin master
```
The old 289-line prompt comes back. Rollback is zero-downtime because the new `state/run/` directory is ignored by the old code path.

## Cloud deployment — Claude Code Routines (decided path)

**Goal:** laptop can be off for 1-2 days while the bot still runs the 6h loop.

**Chosen path:** Claude Code **Routines** (cloud-hosted scheduled agents on Anthropic infra). Confirmed via [blog post](https://claude.com/blog/introducing-routines-in-claude-code) + YouTube transcript. Picked over:
- VPS ($5-6/mo) — works but another box to babysit
- GitHub Actions — free but no Claude reasoning in the loop
- Split architecture — keeps Claude on laptop, doesn't meet "laptop off" requirement
- Anthropic API refactor — kills the "free Claude Code" advantage

### Routine facts (from research)
- Runs on Anthropic cloud — laptop can be off
- Triggers: **schedule** (min 1h interval), API, GitHub webhook
- **Plan limits: Max = 15 routine runs/day** — 6h schedule = 4/day, fits
- Secrets live in **Cloud Environment env vars** (NOT `.env` — cloud clone gets fresh checkout)
- Network modes: **Full** / Trusted / Custom — need Full (or custom allow-list for manifold.markets + reddit.com + news RSS hosts)
- **State persistence: git commit at end of run.** Cloud clone is destroyed after each run.

### BLOCKER before migrating — `logs/` gitignore — RESOLVED (2026-04-17)
Persisted state has been split out of `logs/` into a tracked `state/` directory
(commit `ea4eadf`). Layout now:
- `state/bankroll.json`, `state/active_positions.json`, `state/position_cooldowns.json` — mutable state
- `state/pending_postmortems.jsonl`, `state/pending_actions.jsonl` — cross-run queues
- `state/performance.md` — calibration snapshot read at pre-flight
- `state/YYYY-MM/predictions.jsonl` + `trades.jsonl` — monthly JSONL history
- `state/archive/*.gz` — rotated older months
- `logs/` stays gitignored (scan CSVs, summary CSVs, other transient noise)

Cloud routine's end-of-run commit is therefore: `git add state/ && git commit && git push`.

### Routine setup checklist (for the new chat)
1. ~~Fix `logs/` gitignore blocker~~ — done (commit `ea4eadf`)
2. **Rotate the Manifold API key** — the old key was pasted in previous chat history (value intentionally redacted here to avoid committing it)
3. On claude.ai → Routines → Create:
   - Source: this repo (`master` branch)
   - Schedule: every 6h
   - Cloud Environment env var: `MANIFOLD_API_KEY=<new rotated key>`
   - Network access: **Full** (or custom: manifold.markets, reddit.com, news.google.com, feeds.reuters.com, feeds.bbci.co.uk)
4. Routine prompt: adapt `.claude/skills/polybot-run/SKILL.md` with:
   - Use `$MANIFOLD_API_KEY` from env (no `.env` file in cloud)
   - Final step: `git add state/ logs/YYYY-MM/*.jsonl && git commit -m "routine run $(date)" && git push origin master`
5. First run: watch the transcript, verify state commits back to master

### Local test — already done (2026-04-17)
Ran full pipeline live with real Manifold account (M$1,099.75). Results:
- 8 markets scanned, 8 predictions logged
- 0 PLACED, 3 BLOCKED on risk (EDGE_FAIL, DIRECTION_FAIL, EV_FAIL all fired correctly), 4 SKIPPED pre-execute
- Bankroll synced with real Manifold balance
- Risk gates verified working end-to-end
- Missing dep installed: `feedparser==6.0.11` (and the rest of `requirements.txt`)
- Initial state files seeded under `logs/` with real balance (not the M$10k default)

## Constraints & conventions

- Cost-conscious: prefer Claude Code over Anthropic API
- Web scraping: Exa MCP + WebFetch + Reddit JSON + RSS (no paid APIs)
- Manifold first, Polymarket via interface later
- Three-layer duplicate prevention: scanner pre-filter → execute `is_held` → registry atomic writes
- JSONL append-only logs, monthly rotation
- Auto mode + subagent-driven-development for execution
- TDD with pytest, freezegun for time mocking
- `validate_risk.py` is sacred — do not modify

## Working directory

`/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/`
Branch: `master` (not `main`).
