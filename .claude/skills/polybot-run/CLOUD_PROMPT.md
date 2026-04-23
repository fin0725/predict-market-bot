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

## Step 0 — Install deps (Bash, before any Python process)

```
pip install -q -r requirements.txt
```

## Step 1 — Setup (Python)

```
python -m scripts.routine_start
```

Use the `-m` module-invocation form, NOT `python scripts/routine_start.py`. The `-m` form adds the project root to `sys.path` so the wrapper can resolve `from scripts.postmortem_writer` and similar imports; direct-script invocation crashes with `ModuleNotFoundError`.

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

```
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

```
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

### Field types — DO NOT drift (these cause SCHEMA_FAIL and abort the run)

- `sources_used` is the INTEGER COUNT of sources you consulted (e.g. `12`).
  It is NOT a list of URLs or source names. Do not emit `["url1", "url2"]`.
- `reasoning.key_evidence_for` and `reasoning.key_evidence_against` are
  JSON ARRAYS of short bullet strings (e.g. `["fact A", "fact B"]`).
  They are NOT single paragraph strings. Even if you have one point,
  wrap it: `["the one point"]`. Empty array `[]` is allowed for
  "nothing notable".
- `p_model`, `p_market`, `edge` are plain JSON numbers (e.g. `0.67`),
  not strings, not percentages (`"67%"`).
- `side` is literally `"YES"` or `"NO"` (uppercase).
- `confidence` is one of `"VERY_LOW" | "LOW" | "MEDIUM" | "HIGH"`.
- `skip_reason` must be a non-empty string when `skip_trade: true`;
  use `null` (or omit) when `skip_trade: false`.

## Step 3 — Finish (Python)

```
python -m scripts.routine_finish
```

Module-invocation form, same as step 1.

Then read `state/run/report.json` and print:
  - State (COMPLETED / SCHEMA_FAIL / CRASHED)
  - Outcomes breakdown (PLACED / BLOCKED / SKIPPED counts)
  - Bankroll, open positions, exposure percentage
  - Post-mortem stats (matched / orphaned / remaining)
  - stdout lines from the finish script for commit + push outcome

Then exit. Do not loop. Do not start a second cycle.
