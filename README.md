# PolyBot: an AI prediction-market trading bot

PolyBot trades on [Manifold Markets](https://manifold.markets), a play-money prediction market where people bet on real-world questions ("Will the US strike Yemen by April 30?"). Every six hours it finds open markets, has Claude research each one and estimate a probability, and places a bet when that estimate differs enough from the market price.

I built it to test one question: **can AI trading become a source of passive income?**

## Results (April 17 to June 29, 2026)

| Metric | Value |
|---|---|
| Account | M$1,100 → M$1,452 (**+32%**) |
| Predictions made | 396 (329 skipped, 61 trades placed) |
| Win rate on resolved predictions | **71.2%** (66 resolved) |
| Brier score | **0.147** (always guessing 50% scores 0.25, lower is better) |
| Ran without me | every 6 hours for about 10 weeks, on Claude Code Routines |

The full history is in this repo: every prediction and trade is in [`state/`](state/), and every bad loss with its lesson is in [`references/failure_log.md`](references/failure_log.md).

## How it works

```
 every 6 hours
      │
      ▼
 ┌────────────┐   ┌──────────────────┐   ┌────────────────┐   ┌──────────────┐
 │  Scanner   │──▶│  Claude analyst  │──▶│  Risk checks   │──▶│  Place order │
 │  (Python)  │   │  news, Reddit,   │   │  (Python)      │   │  (Python)    │
 │            │   │  RSS → JSON      │   │                │   │              │
 └────────────┘   └──────────────────┘   └────────────────┘   └──────────────┘
                           ▲                                          │
                           │         ┌──────────────────────┐         │
                           └─────────│  Feedback loop       │◀────────┘
                     reads lessons   │  resolve, score,     │  outcomes
                     before each run │  write post-mortems  │
                                     └──────────────────────┘
```

**The main rule: the AI predicts, plain code decides and acts.** Claude's only job is to read the market list, research it, and write a JSON file of predictions. Python does everything else: scanning, checking the JSON format, risk checks, placing and closing orders, logging, and saving state. The AI never places a trade or closes a position itself, and any change it makes to the code is reverted before the run is saved.

### Trading rules

| Rule | Value |
|---|---|
| Minimum edge to trade | AI probability vs. market price ≥ 4 points |
| Bet size | quarter-Kelly |
| Max per market | 5% of bankroll |
| Drawdown stop | no new trades if account is 8% below its peak |
| Structural skips | markets that are postponed, ambiguous, or may resolve N/A are blocked from future runs |

These rules live in [`scripts/validate_risk.py`](scripts/validate_risk.py) and are locked by tests. The formulas are in [`references/formulas.md`](references/formulas.md).

### The parts

| Part | Files | What it does |
|---|---|---|
| Scanning | `scanner.py`, `do_not_trade.py` | Pulls Manifold markets and filters by liquidity, volume and time to close |
| Analysis | `.claude/skills/polybot-run/` | Instructions for Claude: research, estimate, explain evidence for and against |
| Trading logic | `execute.py`, `scripts/validate_risk.py`, `position_registry.py`, `bankroll.py` | Risk gates, order placement, positions, bankroll |
| Feedback loop | `resolve.py`, `scripts/calibration.py`, `scripts/postmortem_writer.py` | Settles markets, scores accuracy, turns bad losses into written lessons |
| Run wrappers | `scripts/routine_start.py`, `scripts/routine_finish.py` | Lock, setup, validate the AI's output, execute, commit, notify |
| Dashboard | `dashboard/` | Local FastAPI page to watch positions and stop the bot |

Each part was built and tested on its own before being combined. The repo has nearly 300 automated tests.

## What went wrong, and what I changed

The guardrails weren't strict at the start. In the first week:

- The AI misread an instruction to close five positions and **bought into them instead**, opening about M$275 of bets I never wanted.
- Two runs overlapped and **closed the same positions twice**.
- The AI sometimes **forgot to log its predictions**, which would have broken the accuracy tracking.

Every time, the root cause was the same: the AI was doing steps that couldn't be undone, and a prompt is a suggestion, not a guarantee. So I moved closing, logging and locking into tested Python, and the AI's instructions shrank from 289 lines to 95. The design notes are in [`docs/superpowers/specs/`](docs/superpowers/specs/).

The feedback loop also improves the analysis over time. When a bet loses badly, the bot writes a post-mortem into the failure log, and Claude reads that log before every run. For example, after a bad NBA bet, the lesson "on a single game, don't trade a gap smaller than 8 points against the betting line" shows up in later skip decisions.

## Running it locally

```bash
pip install -r requirements.txt
export MANIFOLD_API_KEY=...        # from your Manifold profile
export NTFY_TOPIC=...              # optional: push notifications via ntfy.sh
pytest                             # run the tests
python run_dashboard.py            # dashboard at http://127.0.0.1:8080
```

One trading cycle is: `python -m scripts.routine_start`, then Claude writes `state/run/preds.json` (see `.claude/skills/polybot-run/SKILL.md`), then `python -m scripts.routine_finish`.

## Status

Paused since June 29, 2026. Manifold is play money, so nothing here is financial advice. A Polymarket client is stubbed in `clients/polymarket.py` for a possible real-money version.
