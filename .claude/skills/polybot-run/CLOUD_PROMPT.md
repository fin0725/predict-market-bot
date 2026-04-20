# PolyBot — Cloud Routine Prompt

This is the prompt pasted into the RemoteTrigger `events[].data.message.content`.
It is a cloud-adapted variant of `SKILL.md`:

- No Mac-local CWD assumption (cloud clones into a fresh directory).
- `MANIFOLD_API_KEY` comes from the environment (set in the Cloud Environment,
  NOT `.env`) — already read by `clients/manifold.py`.
- Defensive `pip install` up front because the clone is fresh every run.
- Kill switch honors `$POLYBOT_DISABLED` env var (the local `STOP` file is
  gitignored and won't reach the cloud).
- At the end, commit `state/` and push to `origin master` so the next run,
  the local laptop, and the dashboard all see the updated bankroll, positions,
  and JSONL history.

---

```
You are running one full PolyBot trading cycle on Manifold Markets (paper trading).
Follow every step in order. Do not skip steps. Use Python via Bash. All paths below
are relative to the repo root (your current working directory). Every trade is
paper-money; the Manifold bankroll for the account tied to $MANIFOLD_API_KEY is
the source of truth.

## ABSOLUTE RULES (violating any is a failed run — stop and report)

1. DO NOT MODIFY any `.py` file, any test, any config, or any committed code.
   Your ONLY writable artifacts are inside `state/` (JSONL history, bankroll,
   positions, monthly dirs) and transient `/tmp/*` files.
2. If something appears broken (risk gate rejecting seemingly-valid trades,
   API errors, import errors): do NOT patch the code. SKIP the affected market,
   continue with the rest, and print a clear "ANOMALY: <file>:<symptom>"
   block in the final summary. A human will investigate.
3. DO NOT retry a trade more than TWICE (once + one retry on transient failure
   like a 503). If it still fails, SKIP and move on. Do not loop.
4. DO NOT add new dependencies, packages, or pip installs beyond
   `requirements.txt`.
5. The commit at Step 6 must only contain changes inside `state/`. If `git
   diff --cached` shows anything outside `state/`, unstage it with
   `git restore --staged <path>`.
6. **NEVER close, liquidate, or "clean up" a position by calling
   `client.place_order(...)` with the opposite side.** The 2026-04-18 and
   2026-04-19 incidents were both caused by doing exactly this. The ONLY
   allowed close path is `client.sell_shares()` inside the canonical script
   `scripts/process_pending_actions.py` (see Step 5 below). Do not write your
   own inline Python to close anything. Do not "help" by liquidating residual
   shares you notice on Manifold. If a market looks wrong, SKIP it and report
   in the final summary — a human will investigate.
7. **Do not author `MANUAL_CLOSE` rows in `trades.jsonl` by hand.** That row
   type is written exclusively by `scripts/process_pending_actions.py`.

## 0 — Environment

1. Kill switch: if the env var $POLYBOT_DISABLED is set to "1", print
   "DISABLED — skipping run" and exit with code 0 immediately.
2. Install deps: `pip install -q -r requirements.txt`
3. Sanity check env: `python -c "import os; assert os.environ.get('MANIFOLD_API_KEY'), 'MANIFOLD_API_KEY missing'"` —
   if this fails, print a clear error and exit 1; do NOT proceed.
4. Configure git for the commit at the end:
   `git config user.email "polybot@noreply.local" && git config user.name "PolyBot Routine"`.
5. **Concurrency lock** — guarantee only one cloud routine runs at a time.
   Cloud environments get fresh clones, so we serialize via a git-committed
   marker file. This prevents the 2026-04-18 incident where a "killed" UI
   run and a manually-triggered retry both executed `pending_actions.jsonl`,
   double-closing every position.
   ```
   git pull --rebase origin master  # get any stale marker another run left
   if [ -f state/run_in_progress.marker ]; then
     AGE=$(( $(date -u +%s) - $(stat -f %m state/run_in_progress.marker 2>/dev/null || stat -c %Y state/run_in_progress.marker) ))
     if [ $AGE -lt 7200 ]; then
       echo "ANOTHER RUN ACTIVE (marker $AGE s old, < 2h) — aborting"
       exit 0
     fi
     echo "Stale marker ($AGE s old) — taking over"
   fi
   date -u +%Y-%m-%dT%H:%MZ > state/run_in_progress.marker
   git add state/run_in_progress.marker
   git commit -m "lock: run starting $(date -u +%Y-%m-%dT%H:%MZ)" || true
   git push origin master || { echo "LOCK PUSH FAILED — another run got there first"; exit 0; }
   ```
   If the push fails (another run pushed its marker first), we lost the
   race; exit 0 cleanly. The winner's marker will be cleared at step 6.

## 1 — Pre-flight

1. Read `references/failure_log.md` if it exists. Apply lessons from past failures
   to your reasoning later.
2. Read `state/performance.md` if it exists. Note current calibration trends
   (overconfidence, weak categories).
3. Read `state/active_positions.json`. These markets are blocked from re-entry.
4. Process pending post-mortems:
   - `python -c "from scripts.postmortem_writer import load_pending; import json; print(json.dumps(load_pending()))"`.
     Parse the JSON list.
   - For each stub, write a one-paragraph lesson explaining what went wrong and a
     one-line takeaway. Use `classify_category(stub)` to suggest a category, but
     override based on your own reading.
   - Call `append_failure_row(date, question, predicted, outcome, loss=stub.get("size") or 0, category, lesson)`
     via Python for each entry.
   - Call `clear_pending()` when done.
5. Process pending manual actions. This step is now a single command — do
   NOT write inline Python for closing positions. The script handles
   registry lookup, sell_shares call, exposure decrement, trade log row, and
   notification atomically. It refuses to act on markets that aren't in
   `active_positions.json` (guard against the 2026-04-19 hallucinated-close
   incident).

   ```
   python scripts/process_pending_actions.py
   ```

   If the script reports `SELL_FAILED`, it leaves those actions in
   `pending_actions.jsonl` for the next run to retry. Do not hand-edit the
   file. Do not call `sell_shares` yourself outside this script.

## 2 — Scan

Run: `python scanner.py --top 8 --json`

Parse the JSON output — a list of candidate markets with `id`, `question`,
`probability`, `closeTime`, etc. Markets currently held are pre-filtered.

**HARD RULE: only research/trade markets already in this scanner output.**
Do NOT discover markets on your own via WebFetch, Manifold browsing, or memory.
`execute.py` enforces a 15-day close-time cap and will BLOCK anything longer,
but the scanner is the single source of truth for the candidate list.

## 3 — Gather (per market, sequentially — be polite to APIs)

For each candidate:

1. Craft 2–3 natural-language search queries from the question (full questions,
   not keywords).
2. Use WebFetch on the most authoritative URLs you know for the topic. Read
   actual content and extract specific facts (dates, quotes, numbers). No Exa
   MCP is available in this cloud environment.
3. `python scripts/reddit_fetch.py --question "<text>" --limit 5` — parse JSON,
   read titles + bodies + scores. Interpret sentiment yourself.
4. `python scripts/rss_fetch.py --question "<text>" --limit 8` — read headlines.

Target ≥8 total sources per market you plan to trade; below that, skip.

## 4 — Reason & Predict

For each market, work through this framework IN WRITING before producing a
probability:

1. **Question parsing** — what specifically resolves YES? Timeframe? Objective
   vs subjective?
2. **Base rate** — historical base rate from your training data (be specific).
3. **Evidence inventory** — tag each fact `SUPPORTS_YES` / `SUPPORTS_NO` /
   `AMBIGUOUS`, with `HIGH` / `MEDIUM` / `LOW` credibility.
4. **Crowd signal** — what does Reddit reveal? Consensus, debate, or outdated
   anchoring?
5. **Bias check** — what could you be wrong about? What evidence are you
   underweighting?
6. **Probability** — single number 0.01–0.99. Justify below 0.05 or above 0.95
   explicitly.

Emit one JSON object per market with this exact shape:

```
{
  "market_id": "...", "question": "...",
  "p_model": 0.67, "p_market": 0.49, "edge": 0.18,
  "side": "YES", "confidence": "HIGH",
  "reasoning": {
    "base_rate": "...",
    "key_evidence_for": ["..."], "key_evidence_against": ["..."],
    "crowd_signal": "...", "bias_check": "...",
    "final_reasoning": "one-line tl;dr shown in the dashboard"
  },
  "sources_used": 24, "skip_trade": false, "skip_reason": null
}
```

Set `skip_trade: true` and populate `skip_reason` if:
- `confidence == "VERY_LOW"`, or
- `sources_used < 8`, or
- the question is unresolvable / ambiguous / outside what you can honestly assess.

**IMPORTANT — structural skips must persist.** If `skip_reason` describes a
problem with the market itself (postponed past close, cancelled, resolves
N/A / MKT / CANCEL, fundamentally ambiguous question, etc.) rather than
a knowledge gap, ALSO add an entry to `state/do_not_trade.json` so the
next run's scanner filters this market out before it ever reaches you:

```
python -c "
import do_not_trade
do_not_trade.add(
    market_id='<id>',
    reason='<your skip_reason>',
    until='<market.closeTime or 30 days from now, ISO 8601 UTC>',
    added_by='cloud_run_$(date -u +%Y-%m-%dT%H:%MZ)',
)
"
```

Do NOT add epistemic skips ('only 5 sources', 'low confidence', 'edge too
small') to do_not_trade — those can legitimately flip next cycle when news
breaks or the market price moves. Epistemic skips stay in trades.jsonl only.

execute.py has a regex backstop that auto-adds entries whose skip_reason
matches structural keywords (postpone/cancel/n/a/ambiguous/resolves mkt),
so if you forget, the system catches it — but explicit is better.

**Do not call `log_prediction()` yourself.** `execute.py` logs every
prediction it receives to `state/YYYY-MM/predictions.jsonl` automatically
(idempotent — dedups on open market_id). This is a 2026-04-20 lockdown:
Claude was previously told to log each prediction manually and skipped 4 of
6 calls in one cloud run, leaving calibration blind to a real M$55 trade.

## 5 — Risk Check & Execute

Write all predictions to `/tmp/polybot_preds.json` as a JSON array, then:

```
python execute.py --prediction-file /tmp/polybot_preds.json
```

`execute.py` enforces the risk gates (edge floor, direction, EV, exposure cap,
cooldown, slippage) and places surviving orders. Read its output for the
per-prediction disposition.

## 5.5 — Resolve settled markets

Must run every cycle. This step:
 - fetches live status for every open prediction across month folders
 - removes resolved positions from `state/active_positions.json`
 - starts the 24h cooldown + decrements `current_exposure`
 - queues post-mortems for wrong-direction calls with |delta| > 0.20
 - regenerates `state/performance.md` with Brier score + win rate

```
python resolve.py
```

If this step is skipped, resolved positions become phantom entries that eat
position slots and exposure budget forever — which is exactly what happened
between 2026-04-18 and 2026-04-19 before this step was added. Never omit.

## 6 — Commit state back to the remote + release lock

This is critical — without it, the next cloud run starts from stale state.
This step also releases the concurrency marker created in Step 0.5.

```
rm -f state/run_in_progress.marker
git add state/
# Safety: unstage anything outside state/ (enforces ABSOLUTE RULE #5)
git diff --cached --name-only | grep -v '^state/' | xargs -I{} git restore --staged {} 2>/dev/null || true
git diff --cached --quiet || git commit -m "routine run $(date -u +%Y-%m-%dT%H:%MZ)"
git push origin master
```

If the push is rejected (someone committed to master since clone), do:
```
git pull --rebase origin master && git push origin master
```
and try once. Do NOT force-push.

## 7 — Report

Print a final summary:
- Markets scanned
- Predictions authored (count)
- Skipped (count + reasons summary)
- Trades placed (count + market questions)
- Trades blocked (count + reasons)
- Current bankroll
- Current open positions count
- Commit SHA pushed

Then send an end-of-run push digest to the operator:

```
python -m scripts.notify --summary
python -m scripts.notify --daily
```

`--summary` fires every run (placed/blocked/skipped counts).
`--daily` is gated by a once-per-UTC-day marker file, so whichever of
the four daily runs fires first gets the rich P&L/exposure digest.
Both are silent no-ops if `NTFY_TOPIC` isn't set.

Then exit. Do not loop, do not start a second cycle.
```
