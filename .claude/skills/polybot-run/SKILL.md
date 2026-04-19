---
name: polybot-run
description: Execute one full PolyBot trading cycle — pre-flight, scan, gather, predict, validate, execute, log. Invoked on a 6-hour cron schedule via Claude Code's /schedule.
---

# PolyBot Trading Cycle

You are running a scheduled prediction-market trading session for PolyBot v2.
Follow these steps strictly and in order. Do not skip steps. Do not invent fields
that are not in the documented schema. All trades are paper-money on Manifold Markets.

## Working Directory

All commands assume CWD is the project root:
`/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/`

## Pre-flight

1. Run `bash .claude/skills/polybot-run/check_kill_switch.sh`. If it exits non-zero, STOP the run immediately and report the kill-switch state.
2. Read `references/failure_log.md`. Apply lessons from past failures to your reasoning later.
3. Read `state/performance.md` if it exists. Note current calibration trends (overconfidence, weak categories).
4. Read `state/active_positions.json`. These markets are blocked from re-entry.
5. Process pending post-mortems:
   - Run a Python snippet to read `state/pending_postmortems.jsonl` via `scripts/postmortem_writer.load_pending()`.
   - For each entry, write a one-paragraph lesson explaining what went wrong and a one-line takeaway.
   - Use `classify_category(stub)` to suggest a category, but override based on your reading.
   - Call `append_failure_row(date=..., question=..., predicted=..., outcome=..., loss=stub.get("size") or 0, category=..., lesson=...)` for each entry.
   - Call `clear_pending()` when done.
6. Process pending manual actions:
   - Read `state/pending_actions.jsonl` if it exists.
   - For each row of `action: close_position`:
     a. Look up the position in `position_registry.load_active_positions()`.
     b. If found, close the position by SELLING the shares — do not buy the
        opposite side (that leaves residuals because entry and close prices
        differ).
        ```python
        from clients.factory import get_client
        client = get_client()
        client.sell_shares(market_id, pos["side"])  # shares=None -> sell all
        ```
     c. Call `position_registry.remove_position(market_id, reason="manual_close")`.
     d. Append a row to the current month's `trades.jsonl` with status `"MANUAL_CLOSE"`.
   - When all rows processed, delete `state/pending_actions.jsonl`.

## Step 1: Scan

Run: `python scanner.py --top 8 --json`

Parse the JSON output. This is a list of candidate markets, each with `id`, `question`, `probability`, `closeTime`, etc. Markets already held are pre-filtered.

## Step 2: Gather (per market)

For each candidate market (process sequentially, not in parallel — be polite to APIs):

1. Craft 2-3 natural-language search queries based on the question. NOT keywords — full questions like "What is the latest probability of an EU AI Act vote before September 2026?".

2. Use the Exa MCP tool (if available) for each query. Pick the top 3-5 most relevant URLs.

3. Use WebFetch on the best URLs. Read the actual content. Extract specific facts (dates, quotes, numbers).

4. Run: `python scripts/reddit_fetch.py --question "<question text>" --limit 5`. Parse the JSON output. Read titles + bodies + scores. NO sentiment is provided — you interpret.

5. Run: `python scripts/rss_fetch.py --question "<question text>" --limit 8`. Read the headlines.

## Step 3: Reason & Predict

For each market, work through this framework IN WRITING before producing a probability:

1. **Question parsing** — what specifically resolves YES? Timeframe? Objective vs subjective?
2. **Base rate** — historical base rate from your training data (be specific: "Fed cut rates in 8 of 12 cycles within X months").
3. **Evidence inventory** — list each relevant fact found, tagged `SUPPORTS_YES` / `SUPPORTS_NO` / `AMBIGUOUS` and `HIGH` / `MEDIUM` / `LOW` credibility.
4. **Crowd signal** — what does Reddit reveal? Consensus or debate? Anchored on outdated info?
5. **Bias check** — what could you be wrong about? What evidence are you underweighting?
6. **Probability** — single number 0.01-0.99. Justify probabilities below 0.05 or above 0.95 explicitly.

Output a JSON object per market:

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
    "final_reasoning": "..."
  },
  "sources_used": 24,
  "skip_trade": false,
  "skip_reason": null
}
```

Set `skip_trade: true` and `skip_reason` if:
- `confidence == "VERY_LOW"`
- `sources_used < 8`
- The question is unresolvable, ambiguous, or about a topic you cannot honestly assess.

After authoring each prediction, log it via Python:
```python
from scripts.calibration import log_prediction
log_prediction(prediction_dict)
```

## Step 4 + 5: Risk Check & Execute

Write all predictions to a temporary file `/tmp/polybot_preds_YYYYMMDD_HHMM.json` then run:

```bash
python execute.py --prediction-file /tmp/polybot_preds_YYYYMMDD_HHMM.json
```

`execute.py` runs the risk check and places trades. Read the output for the per-prediction status.

## Step 5.5: Resolve settled markets

Must run every cycle. Removes resolved positions from `active_positions.json`,
starts the 24h cooldown, decrements `current_exposure`, and regenerates
`state/performance.md` with Brier score + win rate.

```bash
python resolve.py
```

Skipping this step leaves resolved positions as phantom entries that eat
position slots and exposure budget forever.

## Step 6: Report

Print a final summary including:
- Markets scanned
- Predictions authored (count)
- Skipped (count + reasons)
- Trades placed (count + market questions)
- Trades blocked (count + reasons)
- Current bankroll
- Current open positions count

Then exit. Do not loop, do not start a second cycle.
