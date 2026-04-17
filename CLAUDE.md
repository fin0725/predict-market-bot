# PolyBot v2 — Project Context

AI-powered prediction market trading bot. Claude is the "brain" for both web research and probability prediction; Python handles deterministic work (API calls, risk gates, logging, position tracking).

## Architecture

**Split of responsibilities:**
- **Python** — platform clients, risk validation, position registry, calibration, log rotation, dashboard.
- **Claude (via Code skill)** — orchestrates the loop, does web research, produces calibrated probability predictions.

**Loop (every 6h):** scanner → Claude research+predict → execute → (later) resolve.

**Platforms:** Manifold Markets live (paper trading, Thailand-friendly). Polymarket stubbed for future migration via `PredictionMarketClient` ABC.

## Key files

- [scanner.py](scanner.py) — fetches Manifold markets, filters held positions, supports `--top N --json`
- [execute.py](execute.py) — gates: STOP file → already-held → cooldown (24h) → slippage (2pp) → risk check → limit order → exposure update
- [resolve.py](resolve.py) — fetches outcomes, decrements `current_exposure`, queues post-mortems only when side wrong AND |delta| > 0.20
- [validate_risk.py](validate_risk.py) — Kelly criterion + risk gates. Locked down by `tests/test_validate_risk.py`; only a human-reviewed commit with updated tests may change it. (On 2026-04-17 the first cloud routine discovered a real NO-side EV/Kelly bug and patched it live; correctness confirmed, regression tests added, cloud prompt now forbids any `.py` edits.)
- [bankroll.py](bankroll.py) — replaces v1 portfolio.json
- [position_registry.py](position_registry.py) — atomic writes (temp+rename), 24h cooldown after close
- [rotate_logs.py](rotate_logs.py) — monthly gzip archiving
- [clients/](clients/) — `base.py` (ABC), `manifold.py` (live), `polymarket.py` (stub), `factory.py` (env-based)
- [scripts/calibration.py](scripts/calibration.py) — JSONL v2 schema, Brier scoring, cross-month aggregation
- [scripts/log_paths.py](scripts/log_paths.py) — centralized path resolution
- [scripts/reddit_fetch.py](scripts/reddit_fetch.py), [scripts/rss_fetch.py](scripts/rss_fetch.py) — raw data CLIs (Claude consumes)
- [dashboard/](dashboard/) — FastAPI + HTMX at 127.0.0.1:8080, Stop/Resume/ForceScan/Close, ETag caching
- [run_dashboard.py](run_dashboard.py) — dashboard launcher
- `.claude/skills/polybot-run/SKILL.md` — full orchestration prompt

## Spec & plan

- [docs/superpowers/specs/2026-04-17-polybot-v2-design.md](docs/superpowers/specs/2026-04-17-polybot-v2-design.md) — 16-section design (792 lines)
- [docs/superpowers/plans/2026-04-17-polybot-v2-implementation.md](docs/superpowers/plans/2026-04-17-polybot-v2-implementation.md) — 4,706-line plan, 8 phases TDD

## Status

**Complete:** All 7 implementation phases shipped. 105 tests passing across ~33 commits on `master`. Code review fixes all applied:
- `current_exposure` decremented on resolve
- `cooldown_active` enforced in execute
- `place_order` uses `limit_prob` (Manifold `limitProb`)
- `get_open_positions` filter inverted bug fixed
- `_enqueue_postmortem` includes `p_market_at_pred`

**Deferred (low priority):** STOP file CWD-relative path; MKT resolution Brier scoring (cascading edge case).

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
