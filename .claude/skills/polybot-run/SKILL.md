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
python -m scripts.routine_start
```

Use the `-m` form, not `python scripts/routine_start.py` — direct-script invocation would crash with `ModuleNotFoundError`.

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

Field types — SCHEMA_FAIL if wrong:
- `sources_used`: integer count (e.g. `12`), NOT a list of URLs.
- `reasoning.key_evidence_for` / `key_evidence_against`: JSON array of
  short bullet strings (e.g. `["fact A", "fact B"]`), NOT a single
  paragraph. Wrap single points: `["one point"]`. Empty `[]` is allowed.
- `p_model` / `p_market` / `edge`: plain numbers, not `"67%"` strings.
- `side`: `"YES"` or `"NO"` uppercase. `confidence`: one of
  `"VERY_LOW" | "LOW" | "MEDIUM" | "HIGH"`.

## Step 3 — Finish

```bash
python -m scripts.routine_finish
```

Same `-m` requirement as step 1.

Then read `state/run/report.json` and print the summary (outcomes,
bankroll, open positions, post-mortem stats). Exit.

Do not loop. Do not start a second cycle.
