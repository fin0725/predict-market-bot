# PolyBot v2 — Claude-Powered Prediction Market Trading Bot

**Status:** Design Approved
**Date:** 2026-04-17
**Owner:** fin
**Project Path:** `/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/`

---

## 1. Overview

PolyBot v2 is a scheduled, autonomous prediction market trading bot that uses Claude Code as both the orchestrator and the reasoning engine. It scans Manifold Markets for opportunities, gathers intelligence from multiple sources (Exa semantic search, Reddit API, web scraping), uses Claude to reason about probability, validates trades through deterministic risk checks, and executes paper trades.

**Core principle:** Python handles data fetching and math. Claude handles thinking. Neither does the other's job.

### Why v2?

The v1 bot's research layer was the weak link:
- Keyword extraction missed the actual question's meaning
- VADER sentiment on headlines produced noisy, shallow signals
- Twitter/Reddit keyword matching surfaced irrelevant content
- Bayesian + Groq ensemble was rigid and disconnected from real-world reasoning
- Predictions had low confidence because the data didn't address the question

v2 replaces the research and prediction layers with Claude's contextual reasoning while keeping the proven scanner and risk-management infrastructure intact.

### Goals

- Improve prediction quality through context-aware research and reasoning
- Eliminate fragile dependencies (cookie-based Twitter scraping, multi-API LLM ensembles)
- Run fully autonomously on a schedule with zero per-API-call cost (uses Claude Code subscription)
- Stay platform-agnostic: Manifold today, Polymarket tomorrow
- Build a system that learns from its mistakes through structured feedback loops

### Non-goals

- Real-money trading (paper trading only at v2 launch)
- Trading on Polymarket directly at launch (architecture supports it, implementation deferred)
- Real-time/streaming execution (scheduled batch runs only)
- Beating professional quant traders (target retail-level edge)

---

## 2. Architecture

### High-level pipeline

Runs on a 6-hour cron schedule via Claude Code's `/schedule` feature.

```
SCHEDULE (Claude Code, cron-based)
  │
  ├─ STEP 0: PRE-FLIGHT
  │   ├─ Check kill switch (STOP file)
  │   ├─ Read failure_log.md
  │   ├─ Read performance.md
  │   └─ Load active positions
  │
  ├─ STEP 1: SCAN
  │   Python: scanner.py → filtered & ranked market list
  │   Filter out markets already held (active_positions.json)
  │
  ├─ STEP 2: GATHER (per market, top 5-8 markets)
  │   ├─ Claude crafts 2-3 semantic search queries
  │   ├─ Exa MCP → relevant URLs + snippets
  │   ├─ WebFetch → full article content (top 3-5 results)
  │   ├─ Python: reddit_fetch.py → raw posts/comments JSON
  │   └─ Python: rss_fetch.py → news headlines (kept as cheap supplement)
  │
  ├─ STEP 3: REASON & PREDICT (Claude's brain)
  │   Structured reasoning framework:
  │   parse → base rate → evidence inventory →
  │   crowd signal → bias check → probability
  │   Output: structured JSON prediction
  │
  ├─ STEP 4: RISK CHECK
  │   Python: validate_risk.py (unchanged)
  │   Kelly sizing, exposure limits, drawdown gates
  │   Block if market_id in active_positions
  │
  ├─ STEP 5: EXECUTE
  │   Python: execute.py via PredictionMarketClient interface
  │   Manifold today, Polymarket-ready interface for later
  │
  └─ STEP 6: LOG & LEARN
      Update predictions.jsonl, trades.jsonl, active_positions.json
      Calibration metrics computed weekly
```

### Component changes from v1

| Component | v1 Status | v2 Action |
|-----------|-----------|-----------|
| `scanner.py` | Working well | **Keep** — minor refactor to return list, add `--top N` flag |
| `validate_risk.py` | Solid, deterministic | **Keep unchanged** |
| `reddit_scraper.py` | Returns sentiment-scored data | **Refactor** → `scripts/reddit_fetch.py` (CLI wrapper, raw data only, no VADER) |
| `rss_scraper.py` | Keyword-based | **Refactor** → `scripts/rss_fetch.py` (CLI wrapper, raw headlines only, no sentiment) |
| `twitter_scraper.py` | Cookie-based, fragile | **Delete** — Exa surfaces social discussion |
| `sentiment.py` (VADER) | Shallow signal | **Delete** — Claude replaces it |
| `bayesian_model.py` | Rigid | **Delete** |
| `groq_model.py` | API-dependent | **Delete** |
| `openrouter_model.py` | Unused | **Delete** |
| `ensemble.py` | Combines deleted models | **Delete** |
| `research.py` | Keyword + VADER pipeline | **Delete** — Claude orchestrates research via skill |
| `predict.py` | Bayesian + AI ensemble | **Delete** — Claude predicts directly |
| `execute.py` | Hardcoded Manifold calls | **Refactor** — use platform interface |
| `resolve.py` | Resolution polling | **Refactor** — new logging schema, queue post-mortem stubs into `pending_postmortems.jsonl` for next Claude run |
| `compound.py` | Post-trade logging | **Delete** — responsibilities split between `resolve.py` (queues stubs) and the skill (writes post-mortems during pre-flight) |

### New components

- `.claude/skills/polybot-run/SKILL.md` — Claude Code skill that drives the full pipeline
- `clients/base.py` — `PredictionMarketClient` abstract base class
- `clients/manifold.py` — Manifold REST API implementation
- `clients/polymarket.py` — Stub for future Polymarket implementation
- `position_registry.py` — Active position tracking and duplicate prevention
- `rotate_logs.py` — Monthly log rotation script

---

## 3. Step 1: Scanner

**Mostly unchanged from v1.** Existing `scanner.py` is solid.

### Changes

- Refactor `run_scan()` to return a Python list (currently only writes to file)
- Add `--top N` CLI flag so the scheduled run can request a specific count
- After ranking, filter out any `market_id` present in `active_positions.json`

### Unchanged

- All filter thresholds (min liquidity 500, min volume 200, max 30 days, etc.)
- Anomaly detection logic (extreme prob, volume spikes, near-expiry uncertainty)
- Opportunity scoring formula
- Manifold API integration
- Blocked keyword list
- CSV logging for historical tracking

---

## 4. Step 2: Data Gathering

Replace keyword-extraction-based scraping with **structured fetchers that return raw data for Claude to interpret**.

### 4.1 Exa Semantic Search

- Claude reads the market question and crafts 2-3 natural language queries (not keywords)
- Exa returns URLs + content snippets
- Claude picks 3-5 most relevant results for deep reading

**Cost note:** Free tier is 1,000 searches/month. At ~90 searches/day (5 markets × 3 queries × 6 runs), free tier lasts ~11 days. Paid tier may be needed once active. Acceptable trade-off for quality.

### 4.2 WebFetch (Deep Reading)

- Built-in Claude Code tool, free, no API key
- Claude fetches full article content from selected Exa results
- Claude extracts relevant facts (not sentiment scores) directly into reasoning

### 4.3 Reddit API

- **Refactor existing `reddit_scraper.py`** into `scripts/reddit_fetch.py` (CLI wrapper). Returns raw data only:
  - Post titles, body text, scores, upvote ratios
  - Top 10-15 comments per relevant thread, with scores
  - Subreddit source for credibility weighting
- **Remove** all VADER sentiment, bullish/bearish classification
- Claude interprets the data: top-comment consensus, agreement vs debate, informed vs speculative
- CLI signature: `python scripts/reddit_fetch.py --question "<text>" --subreddits r/economics,r/stocks --limit 5`

### 4.4 RSS (Supplement)

- **Refactor existing `rss_scraper.py`** into `scripts/rss_fetch.py` (CLI wrapper). Returns raw headlines + URLs only.
- Claude reads headlines and decides which to investigate further via WebFetch
- CLI signature: `python scripts/rss_fetch.py --question "<text>" --limit 10`

### Data bundle output

Each market produces a raw bundle that gets passed to Step 3:

```python
{
    "market_id": "...",
    "question": "...",
    "p_market": 0.49,
    "exa_results": [...],       # snippets + URLs
    "full_articles": [...],     # fetched article text
    "reddit_threads": [...],    # raw posts + top comments + scores
    "rss_headlines": [...],     # news headlines + URLs
    "data_gathered_at": "..."
}
```

### Volume per market

- Exa: 10-15 snippets across 2-3 queries
- WebFetch: 3-5 deep-read articles
- Reddit: 3-5 threads × 10-15 comments
- RSS: 5-10 headlines
- **Total: 25-40 data points per market** (vs ~10 noisy keyword matches in v1)

---

## 5. Step 3: Claude Reasoning & Prediction

Single Claude reasoning pass replaces VADER + Bayesian + Groq ensemble.

### Reasoning Framework (enforced by skill prompt)

Claude must work through these steps in order, in writing, before outputting a probability:

1. **Question parsing** — What specifically resolves YES? Timeframe? Objective vs subjective criteria?
2. **Base rate** — Historical base rate for this type of event from training knowledge
3. **Evidence inventory** — List every relevant fact found, tag each as:
   - `SUPPORTS_YES` / `SUPPORTS_NO` / `AMBIGUOUS`
   - Source credibility: `HIGH` / `MEDIUM` / `LOW`
4. **Crowd signal interpretation** — What does Reddit reveal? Consensus or debate? Informed or speculative? Anchored on outdated info?
5. **Bias check** — Explicitly: "What could I be wrong about? What evidence am I underweighting?"
6. **Probability estimate** — Single number 0.01-0.99 with synthesized reasoning

### Output format (structured JSON)

```python
{
    "market_id": "...",
    "question": "...",
    "p_model": 0.67,
    "p_market": 0.49,
    "edge": 0.18,
    "side": "YES",
    "confidence": "HIGH",       # HIGH / MEDIUM / LOW / VERY_LOW
    "reasoning": {
        "base_rate": "...",
        "key_evidence_for": ["...", "..."],
        "key_evidence_against": ["...", "..."],
        "crowd_signal": "...",
        "bias_check": "...",
        "final_reasoning": "..."
    },
    "sources_used": 28,
    "skip_trade": false,
    "skip_reason": null
}
```

### Guardrails

- **Confidence gate:** If `confidence == "VERY_LOW"` or `sources_used < 8`, set `skip_trade: true`
- **Extreme probability guard:** Probabilities below 0.05 or above 0.95 require explicit justification (resolution risk, ambiguous criteria are real)
- **No hallucinated evidence:** All factual claims must trace to a source in the gathered bundle. Training knowledge may inform base rates and reasoning patterns only.

---

## 6. Step 4: Risk Check

**Unchanged.** `validate_risk.py` stays exactly as-is.

### Flow

```python
# Claude's prediction → TradeProposal
proposal = TradeProposal(
    market_id        = prediction["market_id"],
    question         = prediction["question"],
    p_model          = prediction["p_model"],
    p_market         = prediction["p_market"],
    side             = prediction["side"],
    bankroll         = current_bankroll,
    open_positions   = len(active_positions),
    daily_loss       = todays_losses,
    current_exposure = total_exposure,
    peak_bankroll    = peak,
)
result = check_trade(proposal)
```

### Existing rules retained

- Min 4% edge to trade
- Quarter-Kelly sizing
- 5% max per single position
- 50% max total exposure
- 15% daily loss shutoff
- 8% drawdown kill switch
- Max 15 concurrent positions
- Negative EV blocked
- Direction validation (YES requires p_model > p_market)

### New pre-check

Before running risk validation, check `active_positions.json`. If `market_id` is held, block with reason `ALREADY_HELD`.

---

## 7. Step 5: Execution & Platform Abstraction

### Platform interface

```python
class PredictionMarketClient(ABC):
    @abstractmethod
    def get_balance(self) -> float: ...

    @abstractmethod
    def get_open_positions(self) -> list: ...

    @abstractmethod
    def place_order(self, market_id: str, side: str, amount: float) -> dict: ...

    @abstractmethod
    def cancel_order(self, order_id: str) -> dict: ...

    @abstractmethod
    def get_market_price(self, market_id: str) -> float: ...
```

### Implementations

- `clients/manifold.py` — `ManifoldClient` using Manifold REST API (current default)
- `clients/polymarket.py` — `PolymarketClient` stub (raises `NotImplementedError` for now, structure ready for EIP-712 signing)

### Configuration

Single config value selects the active platform:

```python
PLATFORM = "manifold"   # change to "polymarket" later
```

### Execution rules

- Limit orders only (no market orders)
- Slippage check: abort if price moved >2% between prediction and execution
- Kill switch: if `STOP` file exists in project root, halt all trading immediately
- Retry: one retry on API timeout, then skip and log

---

## 8. Step 6: Logging & Calibration

### Tiered logging

**Hot logs (current month, full detail):**
- `logs/2026-04/predictions.jsonl` — full reasoning, source citations
- `logs/2026-04/trades.jsonl` — trade details (size, entry, market_id, prediction_id link)

**Cold logs (rolled monthly, gzipped):**
- `logs/archive/2026-03-predictions.jsonl.gz`
- ~90% smaller, still readable when needed

**Summary log (always small, fast to query):**
- `logs/predictions_summary.csv` — one row per prediction with essentials only
- Columns: market_id, p_model, p_market, edge, side, confidence, decision, outcome, pnl

### What NOT to log

- **Don't log full article text** — only URLs and 1-2 sentence summaries
- **Don't log raw Reddit comment dumps** — only comments Claude actually cited in reasoning
- **Don't log full Exa search results** — only the URLs Claude chose to fetch

This keeps each prediction entry around 2-3KB instead of 20-30KB.

### Rotation

`rotate_logs.py` runs monthly (1st of each month):
- Compresses last month's logs to `logs/archive/`
- Keeps current month uncompressed for active reading

### Calibration metrics

Computed weekly via `calibration.py` (refactor existing):

- **Brier Score** — overall calibration accuracy (target < 0.25)
- **Win rate** — % profitable trades (target > 60%)
- **Sharpe ratio** — risk-adjusted return (target > 2.0)
- **Max drawdown** — peak-to-trough decline
- **Profit factor** — gross profit / gross loss (target > 1.5)
- **Edge realization** — average actual edge vs predicted edge

Output to `logs/performance.md` for at-a-glance review and Claude pre-flight reading.

---

## 9. Duplicate Prevention

### Problem

In v1, every scheduled run treated the world as fresh. Same market kept qualifying through the scanner → same prediction → same trade attempt every 6 hours.

### Solution: Position registry

`logs/active_positions.json` tracks every market the bot currently holds:

```json
{
  "manifold_abc123": {
    "market_id": "manifold_abc123",
    "question": "Will the Fed cut rates before June 2026?",
    "side": "YES",
    "entry_price": 0.49,
    "size": 250,
    "p_model_at_entry": 0.67,
    "entered_at": "2026-04-15T08:00:00Z",
    "expires_at": "2026-06-30T23:59:00Z"
  }
}
```

### Check points

1. **Step 1 (Scanner):** Filter out `market_id`s in active_positions before researching
2. **Step 4 (Risk Check):** Block trade with `ALREADY_HELD` reason if somehow it slipped through
3. **Step 5 (Execute):** Add to active_positions on successful trade

### Re-entry conditions

Three conditions allow re-trading the same `market_id`:

1. **Position closed** — Sold or market resolved. Entry removed by `resolve.py`.
2. **Significant edge change** — New scan shows price moved >10% AND Claude's new prediction has even bigger edge. Adds to position rather than duplicating.
3. **Time-based cooldown** — After a position closes, wait 24 hours before re-entering the same market_id.

### `position_registry.py` API

- `load_active_positions() -> dict`
- `add_position(market_id, side, entry_price, size, ...) -> None`
- `remove_position(market_id, reason) -> None`
- `is_held(market_id) -> bool`
- `cooldown_active(market_id) -> bool`

---

## 10. Calibration & Improvement Loop

### What Claude does automatically (every run)

Pre-flight reads three files; the skill prompt requires Claude to apply learnings:

- `references/failure_log.md` — past mistakes with categorized lessons
- `logs/performance.md` — current calibration stats
- `logs/active_positions.json` — what we already hold

The skill prompt instructs: *"Before researching any market, read failure_log.md and performance.md. Apply lessons from past failures to your reasoning."*

### Auto-generated post-mortems

To avoid extra API costs, post-mortems happen *inside the next scheduled Claude run* — Claude is already loaded, so it costs nothing extra.

Flow:
1. `resolve.py` (daily cron) detects resolved markets and computes per-trade outcome
2. If a trade was wrong by >20% from predicted probability, `resolve.py` writes a *pending post-mortem stub* to `logs/pending_postmortems.jsonl` containing the prediction, reasoning, and outcome
3. The next `polybot-run` skill execution reads `pending_postmortems.jsonl` during pre-flight, asks Claude to write the post-mortem, appends a structured entry to `failure_log.md`, and clears the pending file

Entry format:
```
| 2026-04-12 | "Will GPT-5 launch by May?" | 78% YES | NO | -250 | bad_prediction | Anchored on hype tweets without checking actual product timelines from official sources. Lesson: discount social media buzz when official roadmap data is missing. |
```

### Manual review (periodic)

User actions on a recurring basis:

- **Weekly (5 min):** Glance at `logs/performance.md` for P&L and Brier trend
- **Monthly (30 min):** Read auto-generated `failure_log.md` entries. Decide if any patterns deserve to be promoted from "lessons" to permanent skill rules. Edit `SKILL.md` if so.
- **Quarterly (1-2 hr):** Bigger review — adjust scan thresholds, position sizing, market category filters

### Why Claude won't become superhuman

The base model doesn't fine-tune on your data. Improvements come from:
- Better skill prompts (you write them based on observed failures)
- Better failure log (Claude reads it every run)
- Better category filters (skip markets where Claude underperforms)
- Better calibration thresholds (tune confidence gates)

**Realistic expectation:** A well-tuned system targets 55-62% win rate with positive expected value over hundreds of trades. The 68.4% win rate from the reference architecture was a backtest — live results typically run 5-10% lower.

---

## 11. Skill File & Scheduling

### Skill location

`predict-market-bot/.claude/skills/polybot-run/SKILL.md`

### Skill structure

```markdown
---
name: polybot-run
description: Execute one full PolyBot trading cycle - scan, research, predict, validate, trade
---

# PolyBot Trading Cycle

You are running a scheduled prediction market trading session.
Follow these steps exactly. Do not skip steps.

## Pre-flight
1. Run: bash check_kill_switch.sh - abort if STOP file exists
2. Read references/failure_log.md - learn from past mistakes
3. Read logs/performance.md - check current calibration
4. Read logs/active_positions.json - know what we already hold
5. Process logs/pending_postmortems.jsonl (if any):
   - For each pending entry, write a structured post-mortem
   - Append result to references/failure_log.md
   - Clear the entry from pending_postmortems.jsonl

## Step 1: Scan
Run: python scanner.py --top 8
Read output, get list of candidate markets.
Filter out any market_id already in active_positions.

## Step 2: Gather (per market)
For each remaining candidate:
- Craft 2-3 semantic search queries based on the question
- Use Exa to search, pick top 3-5 results for deep reading
- Use WebFetch to read full content of best results
- Run: python reddit_fetch.py --market-id X (returns raw posts/comments)
- Run: python rss_fetch.py --market-id X (returns headlines)

## Step 3: Reason & Predict
For each market, follow the reasoning framework strictly:
1. Parse the question
2. Establish a base rate
3. Inventory all evidence (tag credibility and direction)
4. Interpret crowd signal
5. Run a bias check
6. Output structured JSON to logs/<month>/predictions.jsonl

## Step 4: Risk Check
For each prediction with skip_trade=false:
Run: python validate_risk.py --prediction-id X
Only proceed if RiskResult.passed == true

## Step 5: Execute
For each approved trade:
Run: python execute.py --prediction-id X
Update logs/active_positions.json on success

## Step 6: Report
Print summary: markets scanned, predictions made, trades placed, trades skipped (with reasons)
```

### Scheduling

```
/schedule "Run polybot-run skill" --cron "0 */6 * * *"
```

Runs every 6 hours. Frequency tunable after observing performance.

### Resolution polling (separate)

```
/schedule "Run python resolve.py" --cron "0 9 * * *"
```

Daily at 9 AM — checks resolved markets, updates P&L, removes from active_positions.

---

## 12. File Layout

```
predict-market-bot/
├── .claude/
│   └── skills/
│       └── polybot-run/
│           └── SKILL.md
├── clients/
│   ├── __init__.py
│   ├── base.py                # PredictionMarketClient ABC
│   ├── manifold.py            # ManifoldClient
│   └── polymarket.py          # PolymarketClient stub
├── scripts/
│   ├── reddit_fetch.py        # raw data, no sentiment
│   ├── rss_fetch.py           # raw headlines
│   └── validate_risk.py       # unchanged
├── docs/
│   └── superpowers/
│       └── specs/
│           └── 2026-04-17-polybot-v2-design.md
├── logs/
│   ├── 2026-04/
│   │   ├── predictions.jsonl
│   │   └── trades.jsonl
│   ├── archive/
│   │   └── 2026-03-predictions.jsonl.gz
│   ├── active_positions.json
│   ├── pending_postmortems.jsonl
│   ├── predictions_summary.csv
│   └── performance.md
├── references/
│   ├── formulas.md            # unchanged
│   ├── platforms.md           # update to add Manifold/Polymarket interface notes
│   └── failure_log.md         # auto-appended by skill pre-flight from pending_postmortems.jsonl
├── scanner.py                 # minor refactor
├── execute.py                 # use platform interface
├── resolve.py                 # refactor: new logging schema + post-mortem queueing
├── position_registry.py       # NEW
├── calibration.py             # refactor for new schema
├── rotate_logs.py             # NEW
└── STOP                       # kill switch (does not exist by default)
```

### Files to delete

- `research.py`
- `predict.py`
- `compound.py`
- `scripts/sentiment.py`
- `scripts/bayesian_model.py`
- `scripts/groq_model.py`
- `scripts/openrouter_model.py`
- `scripts/ensemble.py`
- `scripts/sources/twitter_scraper.py`
- `cookies/` directory (Twitter cookies no longer needed)

---

## 13. Risks & Mitigations

| Risk | Mitigation |
|------|------------|
| Claude hallucinates evidence not in the data bundle | Skill prompt enforces source citation; reasoning framework requires evidence inventory tied to bundle |
| Exa free tier exhausts mid-month | Monitor usage; degrade gracefully to WebSearch if quota hit; budget for paid tier if value confirmed |
| Manifold API rate limits during gather phase | Sequential market processing (not parallel); add 1s delay between requests |
| Same market re-traded due to registry corruption | `position_registry.py` writes are atomic (write to temp + rename); resolve.py validates registry integrity daily |
| Claude reasoning takes too long, blocks subsequent runs | Skill includes per-market timeout; degrade to MEDIUM confidence cap if research times out |
| Cookie/auth fragility | Already removed Twitter cookies; Reddit API uses keys (stable) |
| Calibration drift undetected | Weekly calibration job emits warnings if Brier > 0.30 |
| Polymarket migration breaks logging schema | Platform interface is read-only abstraction; logs reference platform_id in market_id namespacing (e.g., "manifold_abc", "polymarket_xyz") |

---

## 14. Success Criteria

### Phase 1 (first month — observation only)
- 100+ predictions logged with full reasoning
- No bot crashes during scheduled runs
- No duplicate trades on same market
- Brier Score baseline established

### Phase 2 (months 2-3 — small position sizing)
- Win rate > 50%
- Brier Score < 0.30
- At least 5 categorized lessons in `failure_log.md`
- Auto post-mortems running on every loss

### Phase 3 (month 3+ — calibrated operation)
- Win rate > 55%
- Brier Score < 0.25
- Sharpe ratio > 1.5
- Max drawdown < 8% over 90 days
- Ready for Polymarket migration discussion

---

## 15. Open Questions / Future Work

- **Polymarket integration:** EIP-712 wallet signing, USDC handling, geo-blocking workaround
- **Multi-model jury (Approach C):** Add bull/bear/neutral reasoning passes if single-pass calibration plateaus
- **Active position monitoring:** Mid-cycle re-evaluation if news breaks during a held position
- **Notifications:** Push notifications on significant losses or kill-switch activation
- **Backtesting harness:** Replay historical Manifold data to test skill prompt changes before deploying

---

## 16. Local Dashboard

### Purpose

Replace the need to open JSON/JSONL/CSV files manually. Provide a single web view at `http://localhost:8080` that surfaces all bot activity: live positions, P&L, predictions, calibration metrics, failures, and basic operational controls.

### Tech stack

- **Backend:** FastAPI (single Python process, reads existing files directly — no database)
- **Frontend:** Single HTML page with HTMX (server-rendered partials, no SPA build step)
- **Charts:** Chart.js (CDN-loaded, no bundler)
- **Refresh:** 30-second auto-refresh per tab, with last-modified caching (return 304 when unchanged)
- **Access:** localhost only, no auth (binds to 127.0.0.1 explicitly)
- **Layout:** Desktop-first (responsive can be added later)

### Page structure

**Persistent top strip (always visible):**
- Bankroll (current Mana / $)
- Today's P&L
- Win rate (lifetime + 30d toggle)
- Brier Score (30d average)
- Open positions (count / max)
- Bot status indicator (Running / Stopped / Last scan time)

**Five tabs:**

#### Tab 1: Overview
- P&L line chart (last 30 days)
- Win/Loss/Open donut chart
- Calibration chart (predicted vs actual outcome rate, binned, with perfect-calibration reference line)
- Recent activity feed (last 10 mixed events: predictions, trades, resolutions)

#### Tab 2: Open Positions
- Sortable table of active positions (market, side, entry price, current price, unrealized P&L, days held)
- Click row → expands to show original Claude reasoning (base rate, evidence inventory, crowd signal, bias check)
- Warning badges for positions where current price moved against the prediction

#### Tab 3: History (closed trades)
- Filterable table of all closed trades
- Date range filter, win/loss filter, market category filter
- Click row → expand to show original prediction + post-mortem (if any)

#### Tab 4: Predictions (all)
- Every prediction logged (traded AND skipped)
- Filter: Traded / Skipped / All
- Skip reasons shown inline (LOW confidence, ALREADY_HELD, insufficient sources, etc.)
- Click row → full reasoning view

#### Tab 5: Failures
- Failures by category donut chart (`bad_prediction` / `bad_timing` / `bad_execution` / `external_shock`)
- Recent post-mortem cards (parsed from `references/failure_log.md`)
- Auto-detected patterns: "Political markets: 60% loss rate", "HIGH confidence wrong rate: 12%", etc.

### Operational controls

Action buttons (with confirmation modals):

| Control | Effect | Safety mechanism |
|---------|--------|------------------|
| **Stop Bot** | Creates `STOP` file in project root | Confirmation modal; visible state change in top strip |
| **Resume Bot** | Deletes `STOP` file | Confirmation modal |
| **Force Scan Now** | Writes `TRIGGER_NOW` flag file; next scheduled check (or watcher) runs the skill | Confirmation modal; rate-limited to once per 10 minutes |
| **Close Position (manual)** | Appends entry to `logs/pending_actions.jsonl`; next bot run executes the close via platform API | Confirmation modal with position details; not a direct API call from dashboard |

**Why pending_actions queue instead of direct API calls?**
The dashboard never touches Manifold/Polymarket APIs directly. All trading actions go through the same `execute.py` path and existing risk-validation flow. Dashboard just *requests* an action; the bot executes it on next run. This keeps trading authority in one place and prevents dashboard bugs from causing unintended trades.

### Smart caching

To avoid wasted CPU on identical refreshes:
- Each tab endpoint computes a content hash (or uses file mtime)
- Returns `304 Not Modified` if hash matches the client's `If-None-Match` header
- Browser uses cached HTML, skips re-render
- Result: 30s "feels real-time" but nearly free when nothing changed

### File layout addition

```
predict-market-bot/
├── dashboard/
│   ├── server.py              # FastAPI app, routes, file readers
│   ├── data_loader.py         # parses JSONL/CSV/MD into view models
│   ├── controls.py            # write-side: STOP file, TRIGGER_NOW, pending_actions
│   ├── templates/
│   │   ├── base.html          # top strip + tab navigation + theme
│   │   ├── overview.html
│   │   ├── positions.html
│   │   ├── history.html
│   │   ├── predictions.html
│   │   └── failures.html
│   └── static/
│       ├── styles.css
│       └── charts.js          # Chart.js configs
└── run_dashboard.py           # convenience launcher (uvicorn 127.0.0.1:8080)
```

### New files the dashboard interacts with

- `STOP` (kill switch) — read state, write to create/delete on user action
- `TRIGGER_NOW` (manual scan request) — written by dashboard, consumed by scheduler/watcher
- `logs/pending_actions.jsonl` — written by dashboard, consumed by next bot run

The bot's skill needs to be updated to:
1. Check `pending_actions.jsonl` during pre-flight and execute pending closes (subject to risk validation)
2. Watch for `TRIGGER_NOW` file (separate cron checking every minute, or invoke skill if file exists)

### Run command

```bash
python run_dashboard.py
# → Listening on http://127.0.0.1:8080
```

Dashboard runs as a separate process from the scheduled bot. They communicate only via shared files. If the dashboard crashes, the bot keeps trading. If the bot crashes, the dashboard still shows last-known state.

### Phasing

To keep the implementation plan tight, the dashboard ships in two phases:

**Phase 1 (alongside core bot):** Read-only views — all 5 tabs, top strip, charts, no controls.

**Phase 2 (after core bot is stable):** Add controls — Stop/Resume/Force Scan/Manual Close.

This way you have observability from day one and add operational power once the bot's behavior is well-understood.
