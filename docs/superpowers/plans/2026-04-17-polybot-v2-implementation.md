# PolyBot v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refactor the existing PolyBot prediction-market trading bot from a Python-driven keyword/VADER pipeline into a Claude-orchestrated system where Python handles deterministic data fetching and risk math while Claude handles research, reasoning, and prediction. Add a local read-only dashboard followed by operational controls.

**Architecture:** Claude Code runs a `polybot-run` skill on a 6-hour cron schedule. The skill calls Python CLI scripts (scanner, reddit_fetch, rss_fetch, validate_risk, execute) for structured tasks and uses Exa MCP + WebFetch for research. A separate FastAPI dashboard reads the bot's logs and presents them at `http://127.0.0.1:8080`.

**Tech Stack:** Python 3.10+, requests, feedparser, FastAPI, Jinja2, Chart.js (CDN), HTMX (CDN), pytest. Manifold Markets API for paper trading. Exa MCP + Claude Code built-in WebFetch for research.

**Spec:** See `docs/superpowers/specs/2026-04-17-polybot-v2-design.md` for the full design rationale.

---

## File Structure

### Files Created

| Path | Responsibility |
|------|----------------|
| `.claude/skills/polybot-run/SKILL.md` | The skill prompt that orchestrates one full trading cycle |
| `clients/__init__.py` | Package marker |
| `clients/base.py` | `PredictionMarketClient` ABC defining the platform interface |
| `clients/manifold.py` | `ManifoldClient` — Manifold REST API implementation |
| `clients/polymarket.py` | `PolymarketClient` — stub raising `NotImplementedError` |
| `clients/factory.py` | `get_client()` returning the active client based on `PLATFORM` env var |
| `position_registry.py` | Active position tracking + duplicate prevention API |
| `rotate_logs.py` | Monthly log rotation (gzips previous month, keeps current uncompressed) |
| `scripts/reddit_fetch.py` | CLI wrapper around the existing Reddit scraper (raw data only, no VADER) |
| `scripts/rss_fetch.py` | CLI wrapper around the existing RSS scraper (raw headlines only, no relevance filtering) |
| `scripts/postmortem_writer.py` | Helper used by the skill to read pending stubs and append to `failure_log.md` |
| `dashboard/__init__.py` | Package marker |
| `dashboard/server.py` | FastAPI app + route handlers |
| `dashboard/data_loader.py` | Reads JSONL/CSV/MD files into view models |
| `dashboard/controls.py` | Phase-2 only: writes STOP file, TRIGGER_NOW flag, pending_actions queue |
| `dashboard/templates/base.html` | Top strip + tab nav + theme |
| `dashboard/templates/overview.html` | Tab 1: P&L chart, win/loss donut, calibration chart, activity feed |
| `dashboard/templates/positions.html` | Tab 2: open positions table with reasoning expander |
| `dashboard/templates/history.html` | Tab 3: closed trades table |
| `dashboard/templates/predictions.html` | Tab 4: all predictions (traded + skipped) |
| `dashboard/templates/failures.html` | Tab 5: post-mortems and category analysis |
| `dashboard/static/styles.css` | Dashboard styling |
| `dashboard/static/charts.js` | Chart.js configurations |
| `run_dashboard.py` | Convenience launcher (uvicorn 127.0.0.1:8080) |
| `tests/__init__.py` | Test package marker |
| `tests/conftest.py` | Pytest fixtures (tmp log dirs, sample data) |
| `tests/test_position_registry.py` | Tests for registry CRUD, cooldown, atomic writes |
| `tests/test_clients_manifold.py` | Tests for ManifoldClient against mocked HTTP |
| `tests/test_clients_factory.py` | Tests for client selection logic |
| `tests/test_rotate_logs.py` | Tests for log rotation logic |
| `tests/test_reddit_fetch_cli.py` | Tests for reddit_fetch CLI output schema |
| `tests/test_rss_fetch_cli.py` | Tests for rss_fetch CLI output schema |
| `tests/test_dashboard_data_loader.py` | Tests for data_loader view-model assembly |
| `tests/test_dashboard_routes.py` | Tests for dashboard route responses |
| `tests/test_dashboard_controls.py` | Tests for controls write-side actions |
| `requirements.txt` | Pinned dependencies |
| `.gitignore` | Ignore venv/, logs/, cookies/, __pycache__, etc. |

### Files Modified

| Path | Change |
|------|--------|
| `scanner.py` | `run_scan()` returns ranked list; new `--top N` CLI flag; filters out market_ids in active_positions.json |
| `execute.py` | Use `get_client()` from `clients.factory` instead of hardcoded Manifold-style logic; consume new prediction schema; record to `logs/<YYYY-MM>/trades.jsonl`; update `active_positions.json` via `position_registry`; consume `pending_actions.jsonl` for manual closes |
| `resolve.py` | Read trades from new `logs/<YYYY-MM>/trades.jsonl` schema; on resolve, remove from active_positions; if predicted-vs-actual delta > 0.20 enqueue stub to `logs/pending_postmortems.jsonl` |
| `scripts/calibration.py` | Read from new `predictions.jsonl`/`resolutions.jsonl` paths; emit `logs/performance.md` with weekly metrics |
| `references/platforms.md` | Add `PredictionMarketClient` interface notes |
| `references/failure_log.md` | Header note: appended automatically by skill pre-flight |

### Files Deleted

| Path | Reason |
|------|--------|
| `research.py` | Replaced by skill orchestration |
| `predict.py` | Replaced by Claude reasoning in skill |
| `compound.py` | Responsibilities split between resolve.py and skill |
| `scripts/sentiment.py` | Claude replaces VADER |
| `scripts/bayesian_model.py` | Claude replaces Bayesian |
| `scripts/groq_model.py` | Single-Claude flow, no extra API |
| `scripts/openrouter_model.py` | Unused |
| `scripts/ensemble.py` | No models to combine |
| `scripts/sources/twitter_scraper.py` | Cookie-based, fragile; Exa surfaces social discussion |
| `scripts/sources/__init__.py` | Whole `sources/` directory removed after moving scrapers |
| `scripts/sources/reddit_scraper.py` | Logic absorbed into `scripts/reddit_fetch.py` |
| `scripts/sources/rss_scraper.py` | Logic absorbed into `scripts/rss_fetch.py` |
| `cookies/` | Twitter cookies no longer needed |
| `logs/predictions.json` | Replaced by `logs/<YYYY-MM>/predictions.jsonl` |
| `logs/portfolio.json` | Replaced by `active_positions.json` + bankroll-state file |
| `logs/paper_trades.json` | Replaced by `logs/<YYYY-MM>/trades.jsonl` |

---

## Phasing

The plan is grouped into seven phases. Each phase ends with a verification checkpoint that must pass before the next phase begins.

| Phase | Scope | Verification |
|-------|-------|--------------|
| **0** | Repo init, dependencies, test harness | `pytest` runs (zero tests is OK); `git log` shows initial commit |
| **1** | Cleanup: delete dead code, set up new directory layout | `git status` clean; no v1-only files remain |
| **2** | Platform abstraction + position registry | All Phase 2 unit tests pass |
| **3** | CLI data fetchers (reddit_fetch, rss_fetch) | CLI output matches documented JSON schema |
| **4** | Logging schema migration + calibration refactor + log rotation | Calibration metrics file generates from sample data |
| **5** | Skill file + scanner refactor + execute refactor + resolve refactor | Manual end-to-end skill run produces a prediction file (paper trade against Manifold) |
| **6** | Dashboard read-only (Tabs 1-5, top strip, smart caching) | All tabs render with sample data; auto-refresh works |
| **7** | Dashboard controls (Stop/Resume/Force Scan/Manual Close) | Controls produce expected file-system side effects |

---

# Phase 0 — Foundation

### Task 0.1: Initialize git repository

**Files:**
- Create: `/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/.gitignore`

- [ ] **Step 1: Create .gitignore**

```gitignore
# Virtual environment
venv/
.venv/
env/

# Python
__pycache__/
*.pyc
*.pyo
*.pyd
.Python
*.egg-info/

# Secrets / cookies
cookies/
.env
*.key

# Bot runtime data
logs/
STOP
TRIGGER_NOW

# IDE
.vscode/
.idea/
.DS_Store

# Tests
.pytest_cache/
.coverage
htmlcov/
```

- [ ] **Step 2: Initialize git**

```bash
cd /Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot
git init
git add .gitignore
git commit -m "chore: initial commit with .gitignore"
```

- [ ] **Step 3: Commit current v1 state as baseline**

```bash
cd /Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot
git add scanner.py execute.py resolve.py research.py predict.py compound.py run.py scripts/ references/ docs/
git commit -m "chore: baseline v1 codebase before v2 refactor"
```

Expected: `git log --oneline` shows two commits.

---

### Task 0.2: Pin dependencies

**Files:**
- Create: `/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/requirements.txt`

- [ ] **Step 1: Write requirements.txt**

```
requests==2.32.3
feedparser==6.0.11
fastapi==0.115.0
uvicorn[standard]==0.32.0
jinja2==3.1.4
python-multipart==0.0.12
pytest==8.3.3
pytest-mock==3.14.0
httpx==0.27.2
freezegun==1.5.1
```

- [ ] **Step 2: Install into venv**

```bash
cd /Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot
source venv/bin/activate
pip install -r requirements.txt
```

Expected: all packages install cleanly.

- [ ] **Step 3: Commit**

```bash
git add requirements.txt
git commit -m "chore: pin v2 dependencies"
```

---

### Task 0.3: Set up test harness

**Files:**
- Create: `/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/tests/__init__.py`
- Create: `/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/tests/conftest.py`
- Create: `/Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot/pytest.ini`

- [ ] **Step 1: Create empty test package marker**

```python
# tests/__init__.py
```

- [ ] **Step 2: Create pytest.ini**

```ini
[pytest]
testpaths = tests
python_files = test_*.py
python_classes = Test*
python_functions = test_*
addopts = -v --tb=short
```

- [ ] **Step 3: Create conftest.py with shared fixtures**

```python
# tests/conftest.py
"""Shared pytest fixtures for PolyBot tests."""
import json
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

# Make project root importable
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))


@pytest.fixture
def tmp_logs(tmp_path, monkeypatch):
    """Provide a temporary logs directory and chdir into project root copy."""
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    (logs_dir / "archive").mkdir()
    (tmp_path / "references").mkdir()
    monkeypatch.chdir(tmp_path)
    return logs_dir


@pytest.fixture
def sample_market():
    """A representative Manifold market dict."""
    return {
        "id": "test_market_001",
        "question": "Will the Fed cut rates before June 2026?",
        "probability": 0.49,
        "totalLiquidity": 1500,
        "volume": 800,
        "closeTime": int((datetime.now(timezone.utc) + timedelta(days=20)).timestamp() * 1000),
        "outcomeType": "BINARY",
        "isResolved": False,
        "url": "https://manifold.markets/test/test-market-001",
    }


@pytest.fixture
def sample_prediction():
    """A representative Claude prediction output."""
    return {
        "market_id": "test_market_001",
        "question": "Will the Fed cut rates before June 2026?",
        "p_model": 0.67,
        "p_market": 0.49,
        "edge": 0.18,
        "side": "YES",
        "confidence": "HIGH",
        "reasoning": {
            "base_rate": "Historical Fed cuts in 8/12 cycles within similar windows.",
            "key_evidence_for": ["Reuters: officials signaled cut", "WSJ: clear path"],
            "key_evidence_against": ["FT: inflation surprise risk"],
            "crowd_signal": "r/economics top comments lean bullish",
            "bias_check": "May overweight recent news; weighed FT counter-evidence.",
            "final_reasoning": "Multiple HIGH-credibility sources align on a cut."
        },
        "sources_used": 24,
        "skip_trade": False,
        "skip_reason": None,
    }
```

- [ ] **Step 4: Verify pytest runs**

```bash
cd /Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot
source venv/bin/activate
pytest
```

Expected: `collected 0 items` (no tests yet), exit code 0.

- [ ] **Step 5: Commit**

```bash
git add tests/ pytest.ini
git commit -m "chore: set up pytest harness with shared fixtures"
```

---

# Phase 1 — Cleanup

### Task 1.1: Delete deprecated v1 files

**Files:**
- Delete: `research.py`, `predict.py`, `compound.py`
- Delete: `scripts/sentiment.py`, `scripts/bayesian_model.py`, `scripts/groq_model.py`, `scripts/openrouter_model.py`, `scripts/ensemble.py`
- Delete: `scripts/sources/twitter_scraper.py`
- Delete: `cookies/`
- Delete: stale `__pycache__/` directories

- [ ] **Step 1: Remove deprecated Python modules**

```bash
cd /Users/fin/Documents/Claude/Projects/PolyBot/predict-market-bot
git rm research.py predict.py compound.py
git rm scripts/sentiment.py scripts/bayesian_model.py scripts/groq_model.py scripts/openrouter_model.py scripts/ensemble.py
git rm scripts/sources/twitter_scraper.py
git rm -r cookies/
```

- [ ] **Step 2: Clear stale pycache**

```bash
find . -path ./venv -prune -o -name __pycache__ -print -exec rm -rf {} +
```

- [ ] **Step 3: Commit deletion**

```bash
git commit -m "chore: remove v1 research/predict/sentiment modules and cookies"
```

Expected: `git status` clean.

---

### Task 1.2: Move and prepare scraper sources

**Files:**
- Move: `scripts/sources/reddit_scraper.py` → preserved temporarily for Task 3.1 to absorb
- Move: `scripts/sources/rss_scraper.py` → preserved temporarily for Task 3.2 to absorb
- Delete (after move tasks complete): `scripts/sources/`

- [ ] **Step 1: Verify the two scrapers still exist**

```bash
ls scripts/sources/
```

Expected output:
```
__init__.py
reddit_scraper.py
rss_scraper.py
```

(twitter_scraper.py was deleted in Task 1.1.)

These files stay in place until Phase 3 absorbs them, after which the `sources/` directory is removed.

---

### Task 1.3: Create new directory skeleton

**Files:**
- Create directories: `clients/`, `dashboard/`, `dashboard/templates/`, `dashboard/static/`, `.claude/skills/polybot-run/`

- [ ] **Step 1: Create directories with package markers where needed**

```bash
mkdir -p clients dashboard/templates dashboard/static .claude/skills/polybot-run
touch clients/__init__.py dashboard/__init__.py
```

- [ ] **Step 2: Commit skeleton**

```bash
git add clients/__init__.py dashboard/__init__.py
git commit -m "chore: create v2 directory skeleton (clients, dashboard, skill)"
```

---

# Phase 2 — Platform Abstraction & Position Registry

### Task 2.1: PredictionMarketClient interface

**Files:**
- Create: `clients/base.py`
- Test: `tests/test_clients_base.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_clients_base.py
"""Tests for PredictionMarketClient abstract base class."""
import pytest

from clients.base import PredictionMarketClient


def test_cannot_instantiate_base_class_directly():
    with pytest.raises(TypeError):
        PredictionMarketClient()


def test_subclass_must_implement_all_methods():
    class Incomplete(PredictionMarketClient):
        def get_balance(self) -> float:
            return 0.0

    with pytest.raises(TypeError):
        Incomplete()


def test_complete_subclass_can_instantiate():
    class Complete(PredictionMarketClient):
        def get_balance(self) -> float: return 0.0
        def get_open_positions(self) -> list: return []
        def place_order(self, market_id, side, amount): return {}
        def cancel_order(self, order_id): return {}
        def get_market_price(self, market_id): return 0.5

    client = Complete()
    assert client.get_balance() == 0.0
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_clients_base.py -v
```

Expected: `ImportError` or `ModuleNotFoundError` for `clients.base`.

- [ ] **Step 3: Implement clients/base.py**

```python
# clients/base.py
"""Abstract base class for prediction market clients."""
from abc import ABC, abstractmethod
from typing import List, Dict


class PredictionMarketClient(ABC):
    """
    Platform-agnostic interface for prediction-market exchanges.

    Implementations: ManifoldClient (paper money), PolymarketClient (real, future).
    All values are denominated in the platform's native unit (Mana for Manifold,
    USDC for Polymarket).
    """

    @abstractmethod
    def get_balance(self) -> float:
        """Return current available balance."""

    @abstractmethod
    def get_open_positions(self) -> List[Dict]:
        """Return list of open positions on the platform."""

    @abstractmethod
    def place_order(self, market_id: str, side: str, amount: float) -> Dict:
        """
        Place a limit order. side is 'YES' or 'NO', amount in native units.
        Returns the platform's order response dict.
        """

    @abstractmethod
    def cancel_order(self, order_id: str) -> Dict:
        """Cancel a pending order by id."""

    @abstractmethod
    def get_market_price(self, market_id: str) -> float:
        """Return current market price (probability) as float in [0, 1]."""
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_clients_base.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add clients/base.py tests/test_clients_base.py
git commit -m "feat(clients): add PredictionMarketClient abstract base"
```

---

### Task 2.2: ManifoldClient

**Files:**
- Create: `clients/manifold.py`
- Test: `tests/test_clients_manifold.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_clients_manifold.py
"""Tests for ManifoldClient using mocked HTTP."""
from unittest.mock import patch, MagicMock

import pytest

from clients.manifold import ManifoldClient


@pytest.fixture
def client():
    return ManifoldClient(api_key="test_key_xyz")


def _mock_response(payload, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


def test_get_market_price_returns_float(client):
    with patch("clients.manifold.requests.get") as mock_get:
        mock_get.return_value = _mock_response({"probability": 0.42})
        price = client.get_market_price("abc")
        assert price == 0.42
        mock_get.assert_called_once()


def test_get_balance_calls_me_endpoint(client):
    with patch("clients.manifold.requests.get") as mock_get:
        mock_get.return_value = _mock_response({"balance": 9500.5})
        bal = client.get_balance()
        assert bal == 9500.5
        url = mock_get.call_args[0][0]
        assert "/me" in url


def test_place_order_yes_sends_correct_payload(client):
    with patch("clients.manifold.requests.post") as mock_post:
        mock_post.return_value = _mock_response({"betId": "bet_123"})
        result = client.place_order("market_abc", "YES", 100.0)
        assert result == {"betId": "bet_123"}
        body = mock_post.call_args.kwargs["json"]
        assert body["contractId"] == "market_abc"
        assert body["outcome"] == "YES"
        assert body["amount"] == 100.0


def test_place_order_invalid_side_raises(client):
    with pytest.raises(ValueError):
        client.place_order("market_abc", "MAYBE", 100.0)


def test_get_open_positions_returns_list(client):
    with patch("clients.manifold.requests.get") as mock_get:
        mock_get.return_value = _mock_response([
            {"id": "p1", "contractId": "m1", "outcome": "YES", "shares": 100},
        ])
        positions = client.get_open_positions()
        assert len(positions) == 1
        assert positions[0]["contractId"] == "m1"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_clients_manifold.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement ManifoldClient**

```python
# clients/manifold.py
"""Manifold Markets implementation of PredictionMarketClient."""
import os
from typing import List, Dict

import requests

from clients.base import PredictionMarketClient


class ManifoldClient(PredictionMarketClient):
    BASE = "https://api.manifold.markets/v0"

    def __init__(self, api_key: str = None, timeout: int = 10):
        self.api_key = api_key or os.environ.get("MANIFOLD_API_KEY", "")
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Key {self.api_key}"
        return h

    def get_balance(self) -> float:
        resp = requests.get(f"{self.BASE}/me", headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        return float(resp.json().get("balance", 0.0))

    def get_open_positions(self) -> List[Dict]:
        resp = requests.get(f"{self.BASE}/bets", headers=self._headers(), timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        return [b for b in data if not b.get("isFilled") is False]

    def place_order(self, market_id: str, side: str, amount: float) -> Dict:
        if side not in ("YES", "NO"):
            raise ValueError(f"side must be 'YES' or 'NO', got {side!r}")
        body = {
            "contractId": market_id,
            "outcome": side,
            "amount": amount,
        }
        resp = requests.post(
            f"{self.BASE}/bet",
            headers=self._headers(),
            json=body,
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def cancel_order(self, order_id: str) -> Dict:
        resp = requests.post(
            f"{self.BASE}/bet/cancel/{order_id}",
            headers=self._headers(),
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def get_market_price(self, market_id: str) -> float:
        resp = requests.get(f"{self.BASE}/market/{market_id}", timeout=self.timeout)
        resp.raise_for_status()
        return float(resp.json().get("probability", 0.5))
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_clients_manifold.py -v
```

Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add clients/manifold.py tests/test_clients_manifold.py
git commit -m "feat(clients): implement ManifoldClient against Manifold REST API"
```

---

### Task 2.3: PolymarketClient stub

**Files:**
- Create: `clients/polymarket.py`
- Test: `tests/test_clients_polymarket.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_clients_polymarket.py
"""Polymarket client is a stub — every method must raise NotImplementedError."""
import pytest

from clients.polymarket import PolymarketClient


@pytest.fixture
def client():
    return PolymarketClient()


def test_get_balance_raises(client):
    with pytest.raises(NotImplementedError):
        client.get_balance()


def test_get_open_positions_raises(client):
    with pytest.raises(NotImplementedError):
        client.get_open_positions()


def test_place_order_raises(client):
    with pytest.raises(NotImplementedError):
        client.place_order("m", "YES", 1.0)


def test_cancel_order_raises(client):
    with pytest.raises(NotImplementedError):
        client.cancel_order("o")


def test_get_market_price_raises(client):
    with pytest.raises(NotImplementedError):
        client.get_market_price("m")
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_clients_polymarket.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement the stub**

```python
# clients/polymarket.py
"""Polymarket stub — to be implemented when geo-blocking and EIP-712 signing is solved."""
from typing import List, Dict

from clients.base import PredictionMarketClient


class PolymarketClient(PredictionMarketClient):
    """Not yet implemented. See spec section 7 for migration plan."""

    _MSG = "PolymarketClient not yet implemented; use ManifoldClient for now."

    def get_balance(self) -> float:
        raise NotImplementedError(self._MSG)

    def get_open_positions(self) -> List[Dict]:
        raise NotImplementedError(self._MSG)

    def place_order(self, market_id: str, side: str, amount: float) -> Dict:
        raise NotImplementedError(self._MSG)

    def cancel_order(self, order_id: str) -> Dict:
        raise NotImplementedError(self._MSG)

    def get_market_price(self, market_id: str) -> float:
        raise NotImplementedError(self._MSG)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_clients_polymarket.py -v
```

Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add clients/polymarket.py tests/test_clients_polymarket.py
git commit -m "feat(clients): add PolymarketClient stub for future implementation"
```

---

### Task 2.4: Client factory

**Files:**
- Create: `clients/factory.py`
- Test: `tests/test_clients_factory.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_clients_factory.py
"""Tests for client factory selecting active platform."""
import pytest

from clients.factory import get_client
from clients.manifold import ManifoldClient
from clients.polymarket import PolymarketClient


def test_default_returns_manifold(monkeypatch):
    monkeypatch.delenv("PLATFORM", raising=False)
    client = get_client()
    assert isinstance(client, ManifoldClient)


def test_explicit_manifold(monkeypatch):
    monkeypatch.setenv("PLATFORM", "manifold")
    client = get_client()
    assert isinstance(client, ManifoldClient)


def test_explicit_polymarket(monkeypatch):
    monkeypatch.setenv("PLATFORM", "polymarket")
    client = get_client()
    assert isinstance(client, PolymarketClient)


def test_unknown_platform_raises(monkeypatch):
    monkeypatch.setenv("PLATFORM", "kalshi")
    with pytest.raises(ValueError, match="Unknown platform"):
        get_client()
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_clients_factory.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement the factory**

```python
# clients/factory.py
"""Returns the active PredictionMarketClient based on the PLATFORM env var."""
import os

from clients.base import PredictionMarketClient
from clients.manifold import ManifoldClient
from clients.polymarket import PolymarketClient


def get_client() -> PredictionMarketClient:
    platform = os.environ.get("PLATFORM", "manifold").lower()
    if platform == "manifold":
        return ManifoldClient()
    if platform == "polymarket":
        return PolymarketClient()
    raise ValueError(f"Unknown platform: {platform!r}. Use 'manifold' or 'polymarket'.")
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_clients_factory.py -v
```

Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add clients/factory.py tests/test_clients_factory.py
git commit -m "feat(clients): add factory for selecting active platform"
```

---

### Task 2.5: Position registry

**Files:**
- Create: `position_registry.py`
- Test: `tests/test_position_registry.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_position_registry.py
"""Tests for active-position tracking and duplicate prevention."""
import json
from datetime import datetime, timezone, timedelta

import pytest
from freezegun import freeze_time

from position_registry import (
    load_active_positions,
    add_position,
    remove_position,
    is_held,
    cooldown_active,
    REGISTRY_PATH,
    COOLDOWN_LOG_PATH,
    COOLDOWN_HOURS,
)


def test_load_returns_empty_when_no_file(tmp_logs):
    assert load_active_positions() == {}


def test_add_then_load(tmp_logs):
    add_position(
        market_id="m1",
        question="Q?",
        side="YES",
        entry_price=0.49,
        size=250,
        p_model_at_entry=0.67,
        expires_at="2026-12-31T00:00:00Z",
    )
    positions = load_active_positions()
    assert "m1" in positions
    assert positions["m1"]["size"] == 250
    assert positions["m1"]["side"] == "YES"


def test_is_held_true_when_present(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    assert is_held("m1") is True
    assert is_held("m_other") is False


def test_remove_drops_position(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    remove_position("m1", reason="resolved")
    assert is_held("m1") is False


def test_remove_writes_cooldown_entry(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    remove_position("m1", reason="resolved")

    with open(COOLDOWN_LOG_PATH) as f:
        data = json.load(f)
    assert "m1" in data


@freeze_time("2026-04-17 10:00:00")
def test_cooldown_active_immediately_after_remove(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    remove_position("m1", reason="resolved")
    assert cooldown_active("m1") is True


def test_cooldown_expires_after_window(tmp_logs):
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    with freeze_time("2026-04-17 10:00:00"):
        remove_position("m1", reason="resolved")
    # Move clock past cooldown
    with freeze_time(f"2026-04-18 11:00:00"):
        assert cooldown_active("m1") is False


def test_atomic_write_uses_temp_file(tmp_logs, monkeypatch):
    """Verify the registry uses temp+rename for safe writes."""
    seen_paths = []
    real_replace = __import__("os").replace

    def spy(src, dst):
        seen_paths.append((src, dst))
        return real_replace(src, dst)

    monkeypatch.setattr("position_registry.os.replace", spy)
    add_position(
        market_id="m1", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    assert len(seen_paths) == 1
    src, dst = seen_paths[0]
    assert src.endswith(".tmp")
    assert dst == REGISTRY_PATH
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_position_registry.py -v
```

Expected: ImportError for `position_registry`.

- [ ] **Step 3: Implement position_registry.py**

```python
# position_registry.py
"""
Active position tracking + duplicate prevention.

Used by:
  - scanner.py to filter already-held markets out of candidate lists
  - validate_risk.py callsite (execute.py) to block duplicate trades
  - resolve.py to remove resolved positions and start cooldown
  - dashboard data_loader to display open positions
"""
import json
import os
from datetime import datetime, timezone, timedelta
from typing import Dict, Optional

REGISTRY_PATH = "logs/active_positions.json"
COOLDOWN_LOG_PATH = "logs/position_cooldowns.json"
COOLDOWN_HOURS = 24


def _ensure_logs_dir() -> None:
    os.makedirs(os.path.dirname(REGISTRY_PATH), exist_ok=True)


def _read_json(path: str, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _atomic_write_json(path: str, data) -> None:
    _ensure_logs_dir()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str)
    os.replace(tmp, path)


def load_active_positions() -> Dict[str, Dict]:
    return _read_json(REGISTRY_PATH, {})


def _load_cooldowns() -> Dict[str, str]:
    return _read_json(COOLDOWN_LOG_PATH, {})


def add_position(
    market_id: str,
    question: str,
    side: str,
    entry_price: float,
    size: float,
    p_model_at_entry: float,
    expires_at: str,
) -> None:
    positions = load_active_positions()
    positions[market_id] = {
        "market_id": market_id,
        "question": question,
        "side": side,
        "entry_price": entry_price,
        "size": size,
        "p_model_at_entry": p_model_at_entry,
        "entered_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": expires_at,
    }
    _atomic_write_json(REGISTRY_PATH, positions)


def remove_position(market_id: str, reason: str) -> Optional[Dict]:
    positions = load_active_positions()
    removed = positions.pop(market_id, None)
    if removed is None:
        return None
    _atomic_write_json(REGISTRY_PATH, positions)

    # Record cooldown
    cooldowns = _load_cooldowns()
    cooldowns[market_id] = datetime.now(timezone.utc).isoformat()
    _atomic_write_json(COOLDOWN_LOG_PATH, cooldowns)

    removed["closed_reason"] = reason
    removed["closed_at"] = cooldowns[market_id]
    return removed


def is_held(market_id: str) -> bool:
    return market_id in load_active_positions()


def cooldown_active(market_id: str) -> bool:
    cooldowns = _load_cooldowns()
    ts = cooldowns.get(market_id)
    if not ts:
        return False
    closed_at = datetime.fromisoformat(ts)
    if closed_at.tzinfo is None:
        closed_at = closed_at.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) < closed_at + timedelta(hours=COOLDOWN_HOURS)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_position_registry.py -v
```

Expected: 8 passed.

- [ ] **Step 5: Commit**

```bash
git add position_registry.py tests/test_position_registry.py
git commit -m "feat: add position registry with atomic writes and 24h cooldown"
```

---

### Phase 2 Verification Checkpoint

- [ ] Run all Phase 2 tests:

```bash
pytest tests/test_clients_base.py tests/test_clients_manifold.py tests/test_clients_polymarket.py tests/test_clients_factory.py tests/test_position_registry.py -v
```

Expected: all green (~25 tests).

---

# Phase 3 — CLI Data Fetchers

### Task 3.1: reddit_fetch CLI

**Files:**
- Create: `scripts/reddit_fetch.py`
- Test: `tests/test_reddit_fetch_cli.py`
- Delete (after this task): `scripts/sources/reddit_scraper.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_reddit_fetch_cli.py
"""Tests for the reddit_fetch CLI wrapper."""
import json
import subprocess
import sys
from unittest.mock import patch, MagicMock

import pytest

from scripts.reddit_fetch import (
    classify_subreddits,
    fetch_subreddit,
    main as cli_main,
    build_argparser,
)


def test_classify_subreddits_picks_economics_for_fed():
    subs = classify_subreddits("Will the Fed cut rates before June?")
    assert "economics" in subs
    assert "predictionmarkets" in subs


def test_classify_subreddits_picks_crypto_for_bitcoin():
    subs = classify_subreddits("Will Bitcoin reach 200k this year?")
    assert any(s in subs for s in ("CryptoCurrency", "Bitcoin"))


def test_fetch_subreddit_returns_raw_post_data(monkeypatch):
    fake = {
        "data": {
            "children": [
                {"data": {
                    "title": "Fed signals cut",
                    "selftext": "Body text here",
                    "permalink": "/r/economics/post1",
                    "score": 312,
                    "upvote_ratio": 0.91,
                    "num_comments": 47,
                    "subreddit": "economics",
                    "created_utc": 1_712_000_000,
                }},
            ]
        }
    }

    def fake_get(*args, **kwargs):
        resp = MagicMock()
        resp.json.return_value = fake
        resp.raise_for_status = MagicMock()
        return resp

    monkeypatch.setattr("scripts.reddit_fetch.requests.get", fake_get)

    posts = fetch_subreddit("economics", "Fed cut rates", limit=5)
    assert len(posts) == 1
    p = posts[0]
    assert p["title"] == "Fed signals cut"
    assert p["score"] == 312
    assert p["upvote_ratio"] == 0.91
    assert p["num_comments"] == 47
    assert "sentiment" not in p   # CRITICAL: no VADER
    assert "compound" not in p


def test_cli_outputs_valid_json(monkeypatch, capsys):
    monkeypatch.setattr(
        "scripts.reddit_fetch.fetch_subreddit",
        lambda sub, q, limit: [{
            "subreddit": sub,
            "title": "Test post",
            "body": "",
            "score": 10,
            "upvote_ratio": 0.8,
            "num_comments": 3,
            "url": "https://reddit.com/x",
            "created_utc": 1_712_000_000,
            "top_comments": [],
        }],
    )

    monkeypatch.setattr(
        sys, "argv",
        ["reddit_fetch.py", "--question", "Will Fed cut?", "--limit", "2"],
    )
    cli_main()
    out = capsys.readouterr().out
    data = json.loads(out)
    assert "posts" in data
    assert "subreddits" in data
    assert isinstance(data["posts"], list)
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_reddit_fetch_cli.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement scripts/reddit_fetch.py**

```python
# scripts/reddit_fetch.py
"""
CLI wrapper that fetches raw Reddit posts/comments for a market question.

Usage:
  python scripts/reddit_fetch.py --question "Will the Fed cut rates?" --limit 5

Outputs JSON to stdout. NO sentiment scoring — Claude interprets the data.
"""
import argparse
import json
import sys
import time
from typing import Dict, List

import requests

HEADERS = {"User-Agent": "PolyBot/2.0 (research bot)"}

SUBREDDIT_MAP = {
    "politics":   ["politics", "worldnews", "geopolitics"],
    "economics":  ["economics", "investing", "finance"],
    "crypto":     ["CryptoCurrency", "Bitcoin", "ethereum"],
    "prediction": ["predictionmarkets", "Polymarket"],
    "general":    ["news", "worldnews"],
}

CRYPTO_KW = ("bitcoin", "btc", "crypto", "ethereum", "eth", "blockchain")
ECON_KW = ("fed", "rate", "inflation", "gdp", "recession", "economy", "market")
POL_KW = ("election", "president", "congress", "senate", "government", "war", "ceasefire")


def classify_subreddits(question: str) -> List[str]:
    """Pick relevant subreddits based on the question text."""
    q = question.lower()
    subs = set(SUBREDDIT_MAP["general"])
    if any(k in q for k in CRYPTO_KW):
        subs.update(SUBREDDIT_MAP["crypto"])
    if any(k in q for k in ECON_KW):
        subs.update(SUBREDDIT_MAP["economics"])
    if any(k in q for k in POL_KW):
        subs.update(SUBREDDIT_MAP["politics"])
    subs.update(SUBREDDIT_MAP["prediction"])
    return sorted(subs)


def fetch_subreddit(subreddit: str, query: str, limit: int = 10) -> List[Dict]:
    """Search a subreddit. Returns raw post dicts (no sentiment)."""
    url = f"https://www.reddit.com/r/{subreddit}/search.json"
    params = {
        "q": query,
        "sort": "top",
        "limit": limit,
        "restrict_sr": "true",
        "t": "week",
    }
    try:
        resp = requests.get(url, headers=HEADERS, params=params, timeout=8)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        print(f"[WARN] r/{subreddit} fetch failed: {e}", file=sys.stderr)
        return []

    posts = []
    for child in data.get("data", {}).get("children", []):
        d = child.get("data", {})
        posts.append({
            "subreddit": d.get("subreddit", subreddit),
            "title": d.get("title", ""),
            "body": d.get("selftext", "")[:1000],
            "score": d.get("score", 0),
            "upvote_ratio": d.get("upvote_ratio", 0.0),
            "num_comments": d.get("num_comments", 0),
            "url": f"https://reddit.com{d.get('permalink', '')}",
            "created_utc": d.get("created_utc", 0),
            "top_comments": [],   # populated by --with-comments flag (future)
        })
    return posts


def build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fetch raw Reddit posts for a market question.")
    p.add_argument("--question", required=True, help="The market question text.")
    p.add_argument("--limit", type=int, default=5, help="Posts per subreddit.")
    p.add_argument("--max-subreddits", type=int, default=6, help="Cap on subreddits hit.")
    return p


def main() -> None:
    args = build_argparser().parse_args()
    subs = classify_subreddits(args.question)[: args.max_subreddits]
    all_posts = []
    for sub in subs:
        posts = fetch_subreddit(sub, args.question, limit=args.limit)
        all_posts.extend(posts)
        time.sleep(0.5)   # polite throttling

    # Deduplicate by title
    seen, unique = set(), []
    for p in all_posts:
        key = p["title"].lower()[:60]
        if key in seen:
            continue
        seen.add(key)
        unique.append(p)

    output = {
        "question": args.question,
        "subreddits": subs,
        "posts": unique,
        "count": len(unique),
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_reddit_fetch_cli.py -v
```

Expected: 4 passed.

- [ ] **Step 5: Delete the old scraper file**

```bash
git rm scripts/sources/reddit_scraper.py
```

- [ ] **Step 6: Commit**

```bash
git add scripts/reddit_fetch.py tests/test_reddit_fetch_cli.py
git commit -m "feat(scripts): add reddit_fetch CLI; remove sources/reddit_scraper"
```

---

### Task 3.2: rss_fetch CLI

**Files:**
- Create: `scripts/rss_fetch.py`
- Test: `tests/test_rss_fetch_cli.py`
- Delete (after this task): `scripts/sources/rss_scraper.py`, `scripts/sources/__init__.py`, `scripts/sources/`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_rss_fetch_cli.py
"""Tests for the rss_fetch CLI wrapper."""
import json
import sys
from unittest.mock import MagicMock, patch

import pytest

from scripts.rss_fetch import (
    google_news_url,
    parse_entry,
    fetch_google_news,
    main as cli_main,
)


def test_google_news_url_encodes_query():
    url = google_news_url("Fed cut rates")
    assert "Fed+cut+rates" in url
    assert url.startswith("https://news.google.com/rss/search")


def test_parse_entry_extracts_required_fields():
    entry = MagicMock()
    entry.get = lambda k, default="": {
        "title": "Fed signals cut",
        "summary": "Some summary",
        "link": "https://example.com/x",
    }.get(k, default)
    entry.published_parsed = (2026, 4, 17, 9, 0, 0, 0, 0, 0)
    article = parse_entry(entry, "Reuters")
    assert article["title"] == "Fed signals cut"
    assert article["url"] == "https://example.com/x"
    assert article["source"] == "Reuters"
    assert article["published"].startswith("2026-04-17")
    # No sentiment fields
    assert "sentiment" not in article
    assert "compound" not in article


def test_cli_outputs_valid_json(monkeypatch, capsys):
    monkeypatch.setattr(
        "scripts.rss_fetch.fetch_google_news",
        lambda q: [
            {"source": "Google News", "title": "Headline 1",
             "summary": "Sum", "url": "https://x/1", "published": None},
        ],
    )
    monkeypatch.setattr("scripts.rss_fetch.fetch_static_feeds", lambda: [])

    monkeypatch.setattr(
        sys, "argv",
        ["rss_fetch.py", "--question", "Fed cut rates", "--limit", "3"],
    )
    cli_main()
    out = capsys.readouterr().out
    data = json.loads(out)
    assert "headlines" in data
    assert isinstance(data["headlines"], list)
    assert "question" in data
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_rss_fetch_cli.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement scripts/rss_fetch.py**

```python
# scripts/rss_fetch.py
"""
CLI wrapper that fetches raw RSS/Google-News headlines for a market question.

Usage:
  python scripts/rss_fetch.py --question "Will the Fed cut rates?" --limit 10

Outputs JSON to stdout. NO sentiment scoring or relevance filtering.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from typing import Dict, List

import feedparser

STATIC_FEEDS = {
    "Reuters World":    "https://feeds.reuters.com/reuters/worldNews",
    "Reuters Business": "https://feeds.reuters.com/reuters/businessNews",
    "BBC World":        "http://feeds.bbci.co.uk/news/world/rss.xml",
    "BBC Business":     "http://feeds.bbci.co.uk/news/business/rss.xml",
}


def google_news_url(query: str) -> str:
    q = query.replace(" ", "+")
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def parse_entry(entry, source_name: str) -> Dict:
    published = None
    if getattr(entry, "published_parsed", None):
        try:
            published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc).isoformat()
        except Exception:
            pass
    return {
        "source": source_name,
        "title": entry.get("title", ""),
        "summary": entry.get("summary", ""),
        "url": entry.get("link", ""),
        "published": published,
    }


def fetch_static_feeds() -> List[Dict]:
    out = []
    for name, url in STATIC_FEEDS.items():
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:20]:
                out.append(parse_entry(entry, name))
        except Exception as e:
            print(f"[WARN] feed {name} failed: {e}", file=sys.stderr)
    return out


def fetch_google_news(query: str) -> List[Dict]:
    out = []
    try:
        feed = feedparser.parse(google_news_url(query))
        for entry in feed.entries:
            out.append(parse_entry(entry, "Google News"))
    except Exception as e:
        print(f"[WARN] Google News failed: {e}", file=sys.stderr)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch raw news headlines for a market.")
    parser.add_argument("--question", required=True)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    headlines = fetch_google_news(args.question) + fetch_static_feeds()

    # Deduplicate by title
    seen, unique = set(), []
    for h in headlines:
        key = h["title"].lower()[:60]
        if key in seen or not key:
            continue
        seen.add(key)
        unique.append(h)
        if len(unique) >= args.limit:
            break

    print(json.dumps({
        "question": args.question,
        "headlines": unique,
        "count": len(unique),
    }, indent=2))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_rss_fetch_cli.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Remove the old sources/ directory**

```bash
git rm scripts/sources/rss_scraper.py
git rm scripts/sources/__init__.py
rmdir scripts/sources
```

- [ ] **Step 6: Commit**

```bash
git add scripts/rss_fetch.py tests/test_rss_fetch_cli.py
git commit -m "feat(scripts): add rss_fetch CLI; remove sources/ directory"
```

---

### Phase 3 Verification Checkpoint

- [ ] Run all Phase 3 tests:

```bash
pytest tests/test_reddit_fetch_cli.py tests/test_rss_fetch_cli.py -v
```

Expected: 7 passed.

- [ ] Smoke test the CLIs end-to-end:

```bash
python scripts/reddit_fetch.py --question "Will the Fed cut rates before June 2026?" --limit 2 | head -30
python scripts/rss_fetch.py --question "Fed rate decision" --limit 3
```

Expected: valid JSON output to stdout.

---

# Phase 4 — Logging Schema, Calibration, Rotation

### Task 4.1: New logging paths and schema

**Files:**
- Create: `scripts/log_paths.py`
- Test: `tests/test_log_paths.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_log_paths.py
"""Tests for monthly log path resolution."""
from datetime import datetime, timezone

from freezegun import freeze_time

from scripts.log_paths import (
    current_month_dir,
    predictions_path,
    trades_path,
    summary_csv_path,
    pending_postmortems_path,
    performance_md_path,
    failure_log_path,
    archive_dir,
)


@freeze_time("2026-04-17")
def test_current_month_dir():
    assert current_month_dir() == "logs/2026-04"


@freeze_time("2026-04-17")
def test_predictions_path():
    assert predictions_path() == "logs/2026-04/predictions.jsonl"


@freeze_time("2026-04-17")
def test_trades_path():
    assert trades_path() == "logs/2026-04/trades.jsonl"


def test_summary_csv_path():
    assert summary_csv_path() == "logs/predictions_summary.csv"


def test_pending_postmortems_path():
    assert pending_postmortems_path() == "logs/pending_postmortems.jsonl"


def test_performance_md_path():
    assert performance_md_path() == "logs/performance.md"


def test_failure_log_path():
    assert failure_log_path() == "references/failure_log.md"


def test_archive_dir():
    assert archive_dir() == "logs/archive"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_log_paths.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement scripts/log_paths.py**

```python
# scripts/log_paths.py
"""Centralized log file path resolution. All other modules import from here."""
import os
from datetime import datetime, timezone


def current_month_dir() -> str:
    return f"logs/{datetime.now(timezone.utc).strftime('%Y-%m')}"


def predictions_path() -> str:
    return os.path.join(current_month_dir(), "predictions.jsonl")


def trades_path() -> str:
    return os.path.join(current_month_dir(), "trades.jsonl")


def summary_csv_path() -> str:
    return "logs/predictions_summary.csv"


def pending_postmortems_path() -> str:
    return "logs/pending_postmortems.jsonl"


def performance_md_path() -> str:
    return "logs/performance.md"


def failure_log_path() -> str:
    return "references/failure_log.md"


def archive_dir() -> str:
    return "logs/archive"


def ensure_current_month_dir() -> str:
    """Create the current month directory if missing and return its path."""
    path = current_month_dir()
    os.makedirs(path, exist_ok=True)
    return path
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_log_paths.py -v
```

Expected: 8 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/log_paths.py tests/test_log_paths.py
git commit -m "feat(logs): add centralized log path resolver"
```

---

### Task 4.2: Refactor calibration.py to new schema

**Files:**
- Modify: `scripts/calibration.py`
- Test: `tests/test_calibration.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_calibration.py
"""Tests for the v2 calibration module."""
import json
import os
from datetime import datetime, timezone

import pytest

from scripts.calibration import (
    log_prediction,
    record_resolution,
    compute_metrics,
    write_performance_md,
)
from scripts.log_paths import predictions_path, performance_md_path


def _read_jsonl(path):
    with open(path, "r") as f:
        return [json.loads(line) for line in f if line.strip()]


def test_log_prediction_appends_to_jsonl(tmp_logs):
    log_prediction({
        "market_id": "m1",
        "question": "Q?",
        "p_model": 0.7,
        "p_market": 0.5,
        "edge": 0.2,
        "side": "YES",
        "confidence": "HIGH",
        "sources_used": 12,
        "skip_trade": False,
    })
    rows = _read_jsonl(predictions_path())
    assert len(rows) == 1
    assert rows[0]["market_id"] == "m1"
    assert "logged_at" in rows[0]


def test_log_prediction_dedupes_open_market(tmp_logs):
    """If a prediction for market m1 is already logged and unresolved, no new line is added."""
    base = {
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 12,
        "skip_trade": False,
    }
    log_prediction(base)
    log_prediction(base)
    rows = _read_jsonl(predictions_path())
    assert len(rows) == 1


def test_record_resolution_updates_outcome(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 12,
        "skip_trade": False,
    })
    record_resolution("m1", outcome=1)
    rows = _read_jsonl(predictions_path())
    assert rows[0]["outcome"] == 1
    assert "brier_component" in rows[0]
    assert rows[0]["brier_component"] == pytest.approx((0.7 - 1) ** 2)


def test_compute_metrics_with_resolutions(tmp_logs):
    """Brier, win rate, sample sizes are correctly computed."""
    for i, (p, side, outcome) in enumerate([
        (0.7, "YES", 1),
        (0.6, "YES", 1),
        (0.4, "NO", 0),
        (0.55, "YES", 0),
    ]):
        log_prediction({
            "market_id": f"m{i}", "question": "Q?", "p_model": p, "p_market": 0.5,
            "edge": p - 0.5, "side": side, "confidence": "HIGH", "sources_used": 10,
            "skip_trade": False,
        })
        record_resolution(f"m{i}", outcome=outcome)

    m = compute_metrics()
    assert m["resolved_count"] == 4
    assert m["win_rate"] == pytest.approx(3 / 4)
    expected_brier = ((0.7-1)**2 + (0.6-1)**2 + (0.4-0)**2 + (0.55-0)**2) / 4
    assert m["brier_score"] == pytest.approx(expected_brier)


def test_write_performance_md_creates_file(tmp_logs):
    write_performance_md({
        "resolved_count": 0,
        "win_rate": 0.0,
        "brier_score": None,
        "open_count": 0,
        "skipped_count": 0,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    })
    assert os.path.exists(performance_md_path())
    body = open(performance_md_path()).read()
    assert "# PolyBot Performance" in body
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_calibration.py -v
```

Expected: ImportError or AttributeError.

- [ ] **Step 3: Replace scripts/calibration.py**

```python
# scripts/calibration.py
"""
Calibration tracking against the v2 logging schema.

Schema:
  predictions.jsonl — one JSON per line, fields:
    market_id, question, p_model, p_market, edge, side, confidence,
    sources_used, skip_trade, logged_at, outcome (None until resolved),
    brier_component (None until resolved)
"""
import json
import os
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional

from scripts.log_paths import (
    predictions_path,
    performance_md_path,
    ensure_current_month_dir,
    current_month_dir,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iter_all_prediction_files() -> Iterable[str]:
    """Yield every predictions.jsonl path across all month folders."""
    if not os.path.isdir("logs"):
        return
    for entry in sorted(os.listdir("logs")):
        path = os.path.join("logs", entry, "predictions.jsonl")
        if os.path.exists(path):
            yield path


def _read_jsonl(path: str) -> List[Dict]:
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _write_jsonl(path: str, rows: List[Dict]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")
    os.replace(tmp, path)


def log_prediction(pred: Dict) -> None:
    """Append a prediction to the current month's predictions.jsonl, dedup by open market_id."""
    ensure_current_month_dir()
    path = predictions_path()
    rows = _read_jsonl(path)

    # Dedup: if any open (unresolved) row exists for this market_id, do not append.
    for r in rows:
        if r.get("market_id") == pred["market_id"] and r.get("outcome") is None:
            return

    enriched = dict(pred)
    enriched.setdefault("logged_at", _utc_now())
    enriched.setdefault("outcome", None)
    enriched.setdefault("brier_component", None)
    rows.append(enriched)
    _write_jsonl(path, rows)


def record_resolution(market_id: str, outcome: int) -> Optional[Dict]:
    """
    Find the open prediction for market_id (across all month folders) and write outcome + Brier.
    Returns the updated row, or None if no open prediction was found.
    """
    for path in _iter_all_prediction_files():
        rows = _read_jsonl(path)
        changed = False
        updated_row = None
        for r in rows:
            if r.get("market_id") == market_id and r.get("outcome") is None:
                r["outcome"] = outcome
                r["brier_component"] = (r["p_model"] - outcome) ** 2
                r["resolved_at"] = _utc_now()
                changed = True
                updated_row = r
        if changed:
            _write_jsonl(path, rows)
            return updated_row
    return None


def compute_metrics() -> Dict:
    """Aggregate metrics across all months."""
    resolved = []
    open_count = 0
    skipped_count = 0
    for path in _iter_all_prediction_files():
        for r in _read_jsonl(path):
            if r.get("skip_trade"):
                skipped_count += 1
                continue
            if r.get("outcome") is None:
                open_count += 1
                continue
            resolved.append(r)

    if not resolved:
        return {
            "resolved_count": 0,
            "win_rate": 0.0,
            "brier_score": None,
            "open_count": open_count,
            "skipped_count": skipped_count,
            "generated_at": _utc_now(),
        }

    wins = sum(
        1 for r in resolved
        if (r["side"] == "YES" and r["outcome"] == 1)
        or (r["side"] == "NO" and r["outcome"] == 0)
    )
    brier = sum(r["brier_component"] for r in resolved) / len(resolved)
    return {
        "resolved_count": len(resolved),
        "win_rate": wins / len(resolved),
        "brier_score": brier,
        "open_count": open_count,
        "skipped_count": skipped_count,
        "generated_at": _utc_now(),
    }


def write_performance_md(metrics: Dict) -> None:
    """Render a human-readable Markdown summary of metrics."""
    os.makedirs(os.path.dirname(performance_md_path()) or ".", exist_ok=True)
    brier = metrics.get("brier_score")
    body = (
        "# PolyBot Performance\n\n"
        f"_Generated: {metrics['generated_at']}_\n\n"
        f"- Resolved predictions: **{metrics['resolved_count']}**\n"
        f"- Win rate: **{metrics['win_rate'] * 100:.1f}%**\n"
        f"- Brier Score: **{brier:.4f}**\n" if brier is not None else
        "- Brier Score: _no resolved predictions yet_\n"
    )
    body += (
        f"- Open predictions: **{metrics['open_count']}**\n"
        f"- Skipped predictions: **{metrics['skipped_count']}**\n"
    )
    with open(performance_md_path(), "w", encoding="utf-8") as f:
        f.write(body)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_calibration.py -v
```

Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/calibration.py tests/test_calibration.py
git commit -m "feat(calibration): rewrite for v2 jsonl schema with cross-month aggregation"
```

---

### Task 4.3: Log rotation script

**Files:**
- Create: `rotate_logs.py`
- Test: `tests/test_rotate_logs.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_rotate_logs.py
"""Tests for monthly log rotation."""
import gzip
import json
import os

from freezegun import freeze_time

from rotate_logs import rotate_previous_months
from scripts.log_paths import archive_dir


def _write_lines(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        for line in lines:
            f.write(line + "\n")


@freeze_time("2026-04-17")
def test_rotate_compresses_previous_month(tmp_logs):
    _write_lines("logs/2026-03/predictions.jsonl", [json.dumps({"x": 1})])
    _write_lines("logs/2026-03/trades.jsonl", [json.dumps({"y": 2})])
    _write_lines("logs/2026-04/predictions.jsonl", [json.dumps({"x": 3})])

    rotate_previous_months()

    # March files moved to archive as gzipped
    assert os.path.exists(f"{archive_dir()}/2026-03-predictions.jsonl.gz")
    assert os.path.exists(f"{archive_dir()}/2026-03-trades.jsonl.gz")
    # April untouched
    assert os.path.exists("logs/2026-04/predictions.jsonl")
    # Original March files removed
    assert not os.path.exists("logs/2026-03/predictions.jsonl")


@freeze_time("2026-04-17")
def test_rotate_is_idempotent(tmp_logs):
    _write_lines("logs/2026-03/predictions.jsonl", [json.dumps({"x": 1})])
    rotate_previous_months()
    rotate_previous_months()  # second call no-op

    archived = f"{archive_dir()}/2026-03-predictions.jsonl.gz"
    assert os.path.exists(archived)
    with gzip.open(archived, "rt") as f:
        content = f.read()
    assert "x" in content


@freeze_time("2026-04-17")
def test_rotate_preserves_current_month(tmp_logs):
    _write_lines("logs/2026-04/predictions.jsonl", [json.dumps({"x": 1})])
    rotate_previous_months()
    assert os.path.exists("logs/2026-04/predictions.jsonl")
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_rotate_logs.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement rotate_logs.py**

```python
# rotate_logs.py
"""
Monthly log rotation: gzip previous months' jsonl files and move to logs/archive/.
Current month is left untouched. Idempotent — safe to run multiple times.

Run via cron on the 1st of each month, or manually:
  python rotate_logs.py
"""
import gzip
import os
import shutil
from datetime import datetime, timezone

from scripts.log_paths import archive_dir, current_month_dir


def rotate_previous_months() -> None:
    if not os.path.isdir("logs"):
        return
    os.makedirs(archive_dir(), exist_ok=True)
    current = current_month_dir().split("/")[-1]   # e.g. "2026-04"

    for entry in sorted(os.listdir("logs")):
        path = os.path.join("logs", entry)
        if not os.path.isdir(path):
            continue
        if entry == current or entry == "archive":
            continue
        # entry looks like "YYYY-MM"
        for fname in os.listdir(path):
            if not fname.endswith(".jsonl"):
                continue
            src = os.path.join(path, fname)
            dst = os.path.join(archive_dir(), f"{entry}-{fname}.gz")
            if os.path.exists(dst):
                # Already archived; just remove the source
                os.remove(src)
                continue
            with open(src, "rb") as f_in, gzip.open(dst, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out)
            os.remove(src)
        # Clean up empty month dir
        try:
            os.rmdir(path)
        except OSError:
            pass


if __name__ == "__main__":
    rotate_previous_months()
    print(f"[ROTATE] Done at {datetime.now(timezone.utc).isoformat()}")
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_rotate_logs.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add rotate_logs.py tests/test_rotate_logs.py
git commit -m "feat: add monthly log rotation with idempotent gzip archiving"
```

---

### Phase 4 Verification Checkpoint

- [ ] Run all Phase 4 tests:

```bash
pytest tests/test_log_paths.py tests/test_calibration.py tests/test_rotate_logs.py -v
```

Expected: 16 passed.

---

# Phase 5 — Skill, Scanner, Execute, Resolve

### Task 5.1: Refactor scanner.py to return list and accept --top flag

**Files:**
- Modify: `scanner.py`
- Test: `tests/test_scanner.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_scanner.py
"""Tests for scanner refactor: return list, --top flag, exclude held positions."""
import json
import sys
from unittest.mock import patch

import pytest

import scanner
from position_registry import add_position


def _market(id, prob=0.5, liq=1000, vol=500, days_to_close=20):
    from datetime import datetime, timezone, timedelta
    return {
        "id": id,
        "question": f"Question {id}?",
        "probability": prob,
        "totalLiquidity": liq,
        "volume": vol,
        "outcomeType": "BINARY",
        "isResolved": False,
        "closeTime": int((datetime.now(timezone.utc) + timedelta(days=days_to_close)).timestamp() * 1000),
        "url": f"https://manifold/{id}",
    }


def test_run_scan_returns_list(monkeypatch, tmp_logs):
    monkeypatch.setattr(scanner, "fetch_markets", lambda limit: [_market("a"), _market("b")])
    result = scanner.run_scan(top=5)
    assert isinstance(result, list)
    assert all("id" in m for m in result)


def test_run_scan_respects_top(monkeypatch, tmp_logs):
    monkeypatch.setattr(scanner, "fetch_markets", lambda limit: [
        _market("a", liq=2000), _market("b", liq=1500), _market("c", liq=1200),
    ])
    result = scanner.run_scan(top=2)
    assert len(result) == 2


def test_run_scan_excludes_held_positions(monkeypatch, tmp_logs):
    monkeypatch.setattr(scanner, "fetch_markets", lambda limit: [_market("a"), _market("b")])
    add_position(
        market_id="a", question="Q?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    result = scanner.run_scan(top=5)
    ids = [m["id"] for m in result]
    assert "a" not in ids
    assert "b" in ids


def test_cli_top_flag(monkeypatch, tmp_logs, capsys):
    monkeypatch.setattr(scanner, "fetch_markets", lambda limit: [_market("a"), _market("b")])
    monkeypatch.setattr(sys, "argv", ["scanner.py", "--top", "1", "--json"])
    scanner.main()
    out = capsys.readouterr().out
    data = json.loads(out)
    assert isinstance(data, list)
    assert len(data) == 1
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_scanner.py -v
```

Expected: AttributeError or fail (no `run_scan(top=...)` signature, no `main()`).

- [ ] **Step 3: Modify scanner.py**

Add this block at the bottom of `scanner.py`, replacing the existing `run_scan()` and `if __name__ == "__main__":` sections:

```python
# scanner.py — append/replace these sections at the bottom

import argparse
import json as _json

from position_registry import is_held


def run_scan(top: int = 10) -> list:
    """Fetch, filter, rank, and return the top N markets (excluding held positions)."""
    raw = fetch_markets(limit=CONFIG["fetch_limit"])
    if not raw:
        return []
    filtered = filter_markets(raw)
    if not filtered:
        return []
    analysed = detect_anomalies(filtered)
    ranked = rank_markets(analysed)

    # Filter out positions we already hold
    ranked = [m for m in ranked if not is_held(m["id"])]

    # Side effects: still log to CSV and write summary JSON for backwards compat
    save_to_csv(ranked, CONFIG["log_file"])
    save_summary_json(ranked, top_n=top)

    return ranked[:top]


def main() -> None:
    parser = argparse.ArgumentParser(description="PolyBot market scanner")
    parser.add_argument("--top", type=int, default=8)
    parser.add_argument("--json", action="store_true",
                        help="Print machine-readable JSON instead of human report.")
    args = parser.parse_args()

    markets = run_scan(top=args.top)
    if args.json:
        keys = ["id", "question", "probability", "totalLiquidity", "volume",
                "days_to_close", "close_date", "opportunity_score",
                "anomaly_flagged", "anomaly_reasons", "url"]
        slim = [{k: m.get(k) for k in keys} for m in markets]
        print(_json.dumps(slim, indent=2))
    else:
        print_report(markets, top_n=args.top)


if __name__ == "__main__":
    main()
```

Remove the original `if __name__ == "__main__": run_scan()` line.

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_scanner.py -v
```

Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add scanner.py tests/test_scanner.py
git commit -m "feat(scanner): return list, add --top/--json flags, filter held positions"
```

---

### Task 5.2: Bankroll state module

**Files:**
- Create: `bankroll.py`
- Test: `tests/test_bankroll.py`

This replaces the v1 `logs/portfolio.json` with a smaller bankroll-only file. Active positions live in `position_registry`; trade history lives in `trades.jsonl`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_bankroll.py
"""Tests for bankroll state."""
import json

from freezegun import freeze_time

from bankroll import (
    load_state,
    save_state,
    reset_daily_loss_if_new_day,
    record_loss,
    record_win,
    BANKROLL_PATH,
    DEFAULT_STATE,
)


def test_load_returns_default_when_missing(tmp_logs):
    state = load_state()
    assert state["bankroll"] == DEFAULT_STATE["bankroll"]
    assert state["peak_bankroll"] == DEFAULT_STATE["bankroll"]


def test_save_and_load_roundtrip(tmp_logs):
    state = load_state()
    state["bankroll"] = 12345.67
    save_state(state)

    state2 = load_state()
    assert state2["bankroll"] == 12345.67


@freeze_time("2026-04-17")
def test_reset_daily_loss_resets_when_new_day(tmp_logs):
    state = load_state()
    state["daily_loss"] = 200.0
    state["last_reset_date"] = "2026-04-15"
    save_state(state)

    state = reset_daily_loss_if_new_day(load_state())
    assert state["daily_loss"] == 0.0
    assert state["last_reset_date"] == "2026-04-17"


@freeze_time("2026-04-17")
def test_reset_daily_loss_noop_same_day(tmp_logs):
    state = load_state()
    state["daily_loss"] = 200.0
    state["last_reset_date"] = "2026-04-17"
    save_state(state)

    state = reset_daily_loss_if_new_day(load_state())
    assert state["daily_loss"] == 200.0


def test_record_loss_decrements_bankroll_and_increments_daily(tmp_logs):
    state = load_state()
    state = record_loss(state, amount=150.0)
    assert state["bankroll"] == DEFAULT_STATE["bankroll"] - 150.0
    assert state["daily_loss"] == 150.0


def test_record_win_increments_bankroll_and_updates_peak(tmp_logs):
    state = load_state()
    state = record_win(state, profit=300.0)
    assert state["bankroll"] == DEFAULT_STATE["bankroll"] + 300.0
    assert state["peak_bankroll"] == state["bankroll"]
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_bankroll.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement bankroll.py**

```python
# bankroll.py
"""
Bankroll state — small JSON file tracking total funds, daily loss, and peak.

Replaces the v1 logs/portfolio.json. Active positions live in position_registry;
trade history lives in trades.jsonl. This file ONLY tracks aggregate bankroll state.
"""
import json
import os
from datetime import datetime, timezone
from typing import Dict

BANKROLL_PATH = "logs/bankroll.json"

DEFAULT_STATE = {
    "bankroll": 10_000.0,
    "peak_bankroll": 10_000.0,
    "daily_loss": 0.0,
    "last_reset_date": "",
    "current_exposure": 0.0,
}


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def load_state() -> Dict:
    if not os.path.exists(BANKROLL_PATH):
        return dict(DEFAULT_STATE)
    with open(BANKROLL_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_state(state: Dict) -> None:
    os.makedirs(os.path.dirname(BANKROLL_PATH), exist_ok=True)
    tmp = BANKROLL_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, BANKROLL_PATH)


def reset_daily_loss_if_new_day(state: Dict) -> Dict:
    today = _today()
    if state.get("last_reset_date") != today:
        state["daily_loss"] = 0.0
        state["last_reset_date"] = today
        save_state(state)
    return state


def record_loss(state: Dict, amount: float) -> Dict:
    state["bankroll"] -= amount
    state["daily_loss"] += amount
    save_state(state)
    return state


def record_win(state: Dict, profit: float) -> Dict:
    state["bankroll"] += profit
    if state["bankroll"] > state["peak_bankroll"]:
        state["peak_bankroll"] = state["bankroll"]
    save_state(state)
    return state
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_bankroll.py -v
```

Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add bankroll.py tests/test_bankroll.py
git commit -m "feat: add bankroll state module replacing v1 portfolio.json"
```

---

### Task 5.3: Refactor execute.py to use platform interface

**Files:**
- Modify (replace): `execute.py`
- Test: `tests/test_execute.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_execute.py
"""Tests for execute.py against the v2 prediction schema and platform interface."""
import json
import os
from unittest.mock import MagicMock

import pytest

import execute
import position_registry
from scripts.log_paths import trades_path


@pytest.fixture
def fake_client(monkeypatch):
    client = MagicMock()
    client.get_market_price.return_value = 0.49
    client.place_order.return_value = {"betId": "bet_xyz"}
    monkeypatch.setattr("execute.get_client", lambda: client)
    return client


def test_skips_when_skip_trade_true(fake_client, tmp_logs, sample_prediction):
    sample_prediction["skip_trade"] = True
    sample_prediction["skip_reason"] = "LOW_CONFIDENCE"
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "SKIPPED"
    fake_client.place_order.assert_not_called()


def test_skips_when_already_held(fake_client, tmp_logs, sample_prediction):
    position_registry.add_position(
        market_id=sample_prediction["market_id"], question="Q?",
        side="YES", entry_price=0.5, size=100, p_model_at_entry=0.6,
        expires_at="2026-12-31T00:00:00Z",
    )
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "ALREADY_HELD" in result["reason"]
    fake_client.place_order.assert_not_called()


def test_aborts_on_slippage(fake_client, tmp_logs, sample_prediction):
    fake_client.get_market_price.return_value = 0.55  # moved 6 pp from 0.49 in prediction
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "SLIPPAGE" in result["reason"]


def test_blocks_when_stop_file_exists(fake_client, tmp_logs, sample_prediction, monkeypatch):
    monkeypatch.chdir(tmp_logs.parent)
    open("STOP", "w").close()
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert "STOP" in result["reason"]
    fake_client.place_order.assert_not_called()


def test_places_trade_and_records_position(fake_client, tmp_logs, sample_prediction):
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "PLACED"
    fake_client.place_order.assert_called_once()
    assert position_registry.is_held(sample_prediction["market_id"])

    # trade row written
    with open(trades_path()) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    assert len(rows) == 1
    assert rows[0]["market_id"] == sample_prediction["market_id"]
    assert rows[0]["status"] == "PLACED"


def test_blocks_when_risk_check_fails(fake_client, tmp_logs, sample_prediction):
    sample_prediction["p_model"] = 0.50   # edge becomes 0.01, below min_edge 0.04
    sample_prediction["edge"] = 0.01
    result = execute.execute_prediction(sample_prediction)
    assert result["status"] == "BLOCKED"
    assert any("EDGE" in f for f in result.get("failures", []))
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_execute.py -v
```

Expected: ImportError or failures (old execute.py uses different schema).

- [ ] **Step 3: Replace execute.py**

```python
# execute.py
"""
=============================================================
  PolyBot v2 — Execution
=============================================================
  Takes a single prediction (Claude's output) and:
    1. Checks STOP kill switch
    2. Checks if market already held → BLOCK
    3. Checks slippage between predicted p_market and live price → BLOCK if > 2pp
    4. Builds a TradeProposal and runs validate_risk.check_trade
    5. If approved, places limit order via the active client
    6. On success: records trade row + adds to position_registry + updates exposure
=============================================================
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Dict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))

from clients.factory import get_client
from validate_risk import TradeProposal, check_trade, print_risk_report
import position_registry
import bankroll
from scripts.log_paths import trades_path, ensure_current_month_dir

SLIPPAGE_LIMIT = 0.02   # 2 percentage points


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_trade(row: Dict) -> None:
    ensure_current_month_dir()
    with open(trades_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, default=str) + "\n")


def execute_prediction(prediction: Dict, expires_at: str = "") -> Dict:
    """
    Execute a single prediction. Returns a status dict:
      {"status": "PLACED" | "BLOCKED" | "SKIPPED", ...}
    """
    market_id = prediction["market_id"]
    question = prediction["question"]
    p_model = prediction["p_model"]
    p_market_at_pred = prediction["p_market"]
    side = prediction["side"]

    # 0. Kill switch
    if os.path.exists("STOP"):
        return _blocked(market_id, question, "STOP_FILE_EXISTS")

    # 1. Skip flag
    if prediction.get("skip_trade"):
        row = {
            "market_id": market_id, "question": question, "status": "SKIPPED",
            "reason": prediction.get("skip_reason", "skip_trade=true"),
            "logged_at": _utc_now(),
        }
        _record_trade(row)
        return row

    # 2. Already held
    if position_registry.is_held(market_id):
        return _blocked(market_id, question, "ALREADY_HELD")

    # 3. Slippage check
    client = get_client()
    try:
        live_price = client.get_market_price(market_id)
    except Exception as e:
        return _blocked(market_id, question, f"PRICE_FETCH_FAILED: {e}")
    if abs(live_price - p_market_at_pred) > SLIPPAGE_LIMIT:
        return _blocked(market_id, question,
                        f"SLIPPAGE: live {live_price:.3f} vs prediction {p_market_at_pred:.3f}")

    # 4. Risk check
    state = bankroll.reset_daily_loss_if_new_day(bankroll.load_state())
    open_count = len(position_registry.load_active_positions())
    proposal = TradeProposal(
        market_id=market_id,
        question=question,
        p_model=p_model,
        p_market=live_price,
        side=side,
        bankroll=state["bankroll"],
        open_positions=open_count,
        daily_loss=state["daily_loss"],
        current_exposure=state["current_exposure"],
        peak_bankroll=state["peak_bankroll"],
    )
    risk = check_trade(proposal)
    print_risk_report(proposal, risk)
    if not risk.passed:
        return _blocked(market_id, question, "RISK_CHECK_FAILED",
                        failures=risk.failures, warnings=risk.warnings)

    # 5. Place order
    try:
        order = client.place_order(market_id, side, risk.position_size)
    except Exception as e:
        return _blocked(market_id, question, f"PLACE_ORDER_FAILED: {e}")

    # 6. Record success
    state["current_exposure"] += risk.position_size
    bankroll.save_state(state)
    position_registry.add_position(
        market_id=market_id, question=question, side=side,
        entry_price=live_price, size=risk.position_size,
        p_model_at_entry=p_model, expires_at=expires_at,
    )
    row = {
        "status": "PLACED",
        "market_id": market_id, "question": question,
        "side": side, "size": risk.position_size,
        "entry_price": live_price, "p_model_at_entry": p_model,
        "edge_at_entry": risk.edge, "ev_at_entry": risk.expected_value,
        "order": order, "logged_at": _utc_now(),
    }
    _record_trade(row)
    return row


def _blocked(market_id: str, question: str, reason: str, **extra) -> Dict:
    row = {
        "status": "BLOCKED",
        "market_id": market_id, "question": question,
        "reason": reason, "logged_at": _utc_now(),
    }
    row.update(extra)
    _record_trade(row)
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description="Execute one or more predictions.")
    parser.add_argument("--prediction-file", required=True,
                        help="Path to a JSON file containing a list of prediction dicts.")
    args = parser.parse_args()
    with open(args.prediction_file, "r", encoding="utf-8") as f:
        preds = json.load(f)
    for p in preds:
        result = execute_prediction(p)
        print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_execute.py -v
```

Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add execute.py tests/test_execute.py
git commit -m "feat(execute): use platform interface, v2 schema, slippage + STOP gates"
```

---

### Task 5.4: Refactor resolve.py to v2 schema and post-mortem queueing

**Files:**
- Modify (replace): `resolve.py`
- Test: `tests/test_resolve.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_resolve.py
"""Tests for resolve.py: outcome parsing, post-mortem queueing, registry cleanup."""
import json
import os
from unittest.mock import patch, MagicMock

import pytest

import resolve
import position_registry
from scripts.calibration import log_prediction
from scripts.log_paths import pending_postmortems_path


def test_parse_outcome_yes():
    assert resolve.parse_outcome({"isResolved": True, "resolution": "YES"}) == 1


def test_parse_outcome_no():
    assert resolve.parse_outcome({"isResolved": True, "resolution": "NO"}) == 0


def test_parse_outcome_cancel():
    assert resolve.parse_outcome({"isResolved": True, "resolution": "CANCEL"}) is None


def test_parse_outcome_open():
    assert resolve.parse_outcome({"isResolved": False}) is None


def test_resolve_open_predictions_removes_from_registry(tmp_logs, monkeypatch):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 12,
        "skip_trade": False,
    })
    position_registry.add_position(
        market_id="m1", question="Q?", side="YES", entry_price=0.5, size=100,
        p_model_at_entry=0.7, expires_at="2026-12-31T00:00:00Z",
    )
    monkeypatch.setattr(
        resolve, "fetch_market",
        lambda mid: {"isResolved": True, "resolution": "YES"},
    )
    summary = resolve.run_resolve()
    assert summary["newly_resolved"] == 1
    assert not position_registry.is_held("m1")


def test_post_mortem_queued_when_prediction_far_off(tmp_logs, monkeypatch):
    log_prediction({
        "market_id": "m_bad", "question": "Q?", "p_model": 0.85, "p_market": 0.5,
        "edge": 0.35, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    monkeypatch.setattr(
        resolve, "fetch_market",
        lambda mid: {"isResolved": True, "resolution": "NO"},
    )
    resolve.run_resolve()
    with open(pending_postmortems_path()) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    assert len(rows) == 1
    assert rows[0]["market_id"] == "m_bad"
    assert rows[0]["predicted"] == 0.85
    assert rows[0]["actual"] == 0


def test_post_mortem_not_queued_when_prediction_close(tmp_logs, monkeypatch):
    log_prediction({
        "market_id": "m_ok", "question": "Q?", "p_model": 0.55, "p_market": 0.5,
        "edge": 0.05, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    monkeypatch.setattr(
        resolve, "fetch_market",
        lambda mid: {"isResolved": True, "resolution": "YES"},
    )
    resolve.run_resolve()
    assert not os.path.exists(pending_postmortems_path()) \
        or os.path.getsize(pending_postmortems_path()) == 0
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_resolve.py -v
```

Expected: failures or attribute errors (old resolve.py uses different paths).

- [ ] **Step 3: Replace resolve.py**

```python
# resolve.py
"""
=============================================================
  PolyBot v2 — Auto Resolver
=============================================================
  Daily job that:
    1. Reads open predictions across all month folders
    2. For each, fetches live status from Manifold API
    3. If resolved: writes outcome via record_resolution()
    4. Removes from active_positions registry (with cooldown)
    5. If predicted-vs-actual delta > 0.20, enqueues a post-mortem stub
       to logs/pending_postmortems.jsonl (consumed by next skill run)
=============================================================
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Dict, List, Optional

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))

from scripts.calibration import (
    record_resolution,
    compute_metrics,
    write_performance_md,
    _iter_all_prediction_files,
    _read_jsonl,
)
from scripts.log_paths import pending_postmortems_path
import position_registry

API_BASE = "https://api.manifold.markets/v0"
POSTMORTEM_DELTA_THRESHOLD = 0.20


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def fetch_market(market_id: str) -> Optional[Dict]:
    try:
        resp = requests.get(f"{API_BASE}/market/{market_id}", timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"[ERROR] Could not fetch market {market_id}: {e}")
        return None


def parse_outcome(market: Dict) -> Optional[int]:
    if not market.get("isResolved"):
        return None
    resolution = market.get("resolution", "").upper()
    if resolution == "YES":
        return 1
    if resolution == "NO":
        return 0
    if resolution == "MKT":
        prob = market.get("resolutionProbability", 0.5)
        return 1 if prob >= 0.5 else 0
    return None   # CANCEL / unknown


def _iter_open_predictions() -> List[Dict]:
    out = []
    for path in _iter_all_prediction_files():
        for r in _read_jsonl(path):
            if r.get("outcome") is None and not r.get("skip_trade"):
                out.append(r)
    return out


def _enqueue_postmortem(prediction: Dict, outcome: int) -> None:
    os.makedirs(os.path.dirname(pending_postmortems_path()), exist_ok=True)
    stub = {
        "market_id": prediction["market_id"],
        "question": prediction["question"],
        "predicted": prediction["p_model"],
        "actual": outcome,
        "delta": abs(prediction["p_model"] - outcome),
        "side": prediction["side"],
        "confidence": prediction.get("confidence"),
        "reasoning": prediction.get("reasoning"),
        "queued_at": _utc_now(),
    }
    with open(pending_postmortems_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(stub, default=str) + "\n")


def run_resolve() -> Dict:
    open_preds = _iter_open_predictions()
    newly_resolved = 0
    still_open = 0
    skipped = 0

    for pred in open_preds:
        market_id = pred["market_id"]
        market = fetch_market(market_id)
        if market is None:
            skipped += 1
            continue
        outcome = parse_outcome(market)
        if outcome is None:
            still_open += 1
            continue

        record_resolution(market_id, outcome)
        position_registry.remove_position(market_id, reason=f"resolved_{outcome}")
        newly_resolved += 1

        if abs(pred["p_model"] - outcome) > POSTMORTEM_DELTA_THRESHOLD:
            _enqueue_postmortem(pred, outcome)

    metrics = compute_metrics()
    write_performance_md(metrics)

    summary = {
        "newly_resolved": newly_resolved,
        "still_open": still_open,
        "skipped": skipped,
        "metrics": metrics,
    }
    print(json.dumps(summary, indent=2, default=str))
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Resolve open predictions and update calibration.")
    parser.parse_args()
    run_resolve()


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_resolve.py -v
```

Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add resolve.py tests/test_resolve.py
git commit -m "feat(resolve): v2 schema, registry cleanup, post-mortem queueing"
```

---

### Task 5.5: Post-mortem writer helper

**Files:**
- Create: `scripts/postmortem_writer.py`
- Test: `tests/test_postmortem_writer.py`

The skill prompt itself authors the analysis text; this script just provides helpers to read/clear pending stubs and append rows to `failure_log.md`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_postmortem_writer.py
"""Tests for the post-mortem writer helpers."""
import json
import os

import pytest

from scripts.postmortem_writer import (
    load_pending,
    clear_pending,
    append_failure_row,
    classify_category,
)
from scripts.log_paths import pending_postmortems_path, failure_log_path


def _write_pending(rows):
    os.makedirs(os.path.dirname(pending_postmortems_path()), exist_ok=True)
    with open(pending_postmortems_path(), "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_load_pending_returns_empty_when_no_file(tmp_logs):
    assert load_pending() == []


def test_load_pending_reads_jsonl(tmp_logs):
    _write_pending([
        {"market_id": "m1", "predicted": 0.8, "actual": 0},
        {"market_id": "m2", "predicted": 0.7, "actual": 0},
    ])
    rows = load_pending()
    assert len(rows) == 2
    assert rows[0]["market_id"] == "m1"


def test_clear_pending_removes_file(tmp_logs):
    _write_pending([{"market_id": "m1"}])
    clear_pending()
    assert not os.path.exists(pending_postmortems_path())


def test_classify_category_bad_prediction_for_high_confidence_loss():
    cat = classify_category({"confidence": "HIGH", "predicted": 0.85, "actual": 0})
    assert cat == "bad_prediction"


def test_classify_category_external_shock_for_close_to_market():
    cat = classify_category({"confidence": "MEDIUM", "predicted": 0.55, "actual": 0,
                             "p_market_at_pred": 0.5})
    assert cat == "external_shock"


def test_append_failure_row_writes_table_row(tmp_logs):
    os.makedirs("references", exist_ok=True)
    open(failure_log_path(), "w").close()
    append_failure_row(
        date="2026-04-12",
        question="Will GPT-5 launch by May?",
        predicted=0.78,
        outcome=0,
        loss=-250,
        category="bad_prediction",
        lesson="Anchored on hype tweets without checking official timelines.",
    )
    body = open(failure_log_path()).read()
    assert "GPT-5" in body
    assert "bad_prediction" in body
    assert "0.78" in body
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_postmortem_writer.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement the writer**

```python
# scripts/postmortem_writer.py
"""
Helpers for processing pending post-mortems during skill pre-flight.

The skill itself authors the lesson prose. This module:
  - loads pending stubs from logs/pending_postmortems.jsonl
  - provides classify_category() heuristic for the skill to use as default
  - appends a row to references/failure_log.md
  - clears the pending file when done
"""
import json
import os
from typing import Dict, List

from scripts.log_paths import pending_postmortems_path, failure_log_path


def load_pending() -> List[Dict]:
    path = pending_postmortems_path()
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def clear_pending() -> None:
    path = pending_postmortems_path()
    if os.path.exists(path):
        os.remove(path)


def classify_category(stub: Dict) -> str:
    """
    Heuristic categorization the skill can override:
      - HIGH confidence + far miss   → bad_prediction
      - prediction near market price → external_shock (we agreed with the crowd)
      - otherwise                    → bad_prediction (default)
    """
    confidence = (stub.get("confidence") or "").upper()
    predicted = stub.get("predicted", 0.5)
    p_market = stub.get("p_market_at_pred")
    if p_market is not None and abs(predicted - p_market) < 0.05:
        return "external_shock"
    if confidence == "HIGH":
        return "bad_prediction"
    return "bad_prediction"


def append_failure_row(
    date: str, question: str, predicted: float, outcome: int,
    loss: float, category: str, lesson: str,
) -> None:
    path = failure_log_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Failure Log\n\n_Auto-appended by skill pre-flight._\n\n"
                    "| Date | Market | Predicted | Outcome | Loss | Category | Lesson |\n"
                    "|------|--------|-----------|---------|------|----------|--------|\n")
    pred_str = f"{predicted:.2f}"
    safe_question = question.replace("|", "\\|")[:90]
    safe_lesson = lesson.replace("|", "\\|")
    row = f"| {date} | {safe_question} | {pred_str} | {outcome} | {loss} | {category} | {safe_lesson} |\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(row)
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_postmortem_writer.py -v
```

Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/postmortem_writer.py tests/test_postmortem_writer.py
git commit -m "feat(postmortems): add helpers for skill to process pending stubs"
```

---

### Task 5.6: Author the polybot-run skill

**Files:**
- Create: `.claude/skills/polybot-run/SKILL.md`
- Create: `.claude/skills/polybot-run/check_kill_switch.sh`

- [ ] **Step 1: Write the kill-switch shell script**

```bash
#!/usr/bin/env bash
# .claude/skills/polybot-run/check_kill_switch.sh
# Exits non-zero if STOP file exists in project root.
if [ -f STOP ]; then
  echo "[KILL_SWITCH] STOP file present — aborting run."
  exit 1
fi
echo "[KILL_SWITCH] OK — no STOP file."
exit 0
```

Make executable:

```bash
chmod +x .claude/skills/polybot-run/check_kill_switch.sh
```

- [ ] **Step 2: Write SKILL.md**

```markdown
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
3. Read `logs/performance.md` if it exists. Note current calibration trends (overconfidence, weak categories).
4. Read `logs/active_positions.json`. These markets are blocked from re-entry.
5. Process pending post-mortems:
   - Run a Python snippet to read `logs/pending_postmortems.jsonl` via `scripts/postmortem_writer.load_pending()`.
   - For each entry, write a one-paragraph lesson explaining what went wrong and a one-line takeaway.
   - Use `classify_category(stub)` to suggest a category, but override based on your reading.
   - Call `append_failure_row(date=..., question=..., predicted=..., outcome=..., loss=stub.get("size") or 0, category=..., lesson=...)` for each entry.
   - Call `clear_pending()` when done.
6. Process pending manual actions:
   - If `logs/pending_actions.jsonl` exists, log a warning that manual actions are not yet wired (Phase 7 adds the close-position handler) and continue. Do not attempt to process the file in this phase.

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
```

- [ ] **Step 3: Verify the skill file exists and is well-formed**

```bash
test -f .claude/skills/polybot-run/SKILL.md && echo "skill present"
test -x .claude/skills/polybot-run/check_kill_switch.sh && echo "kill switch executable"
```

Expected output:
```
skill present
kill switch executable
```

- [ ] **Step 4: Commit**

```bash
git add .claude/skills/polybot-run/
git commit -m "feat(skill): add polybot-run skill with pre-flight, gather, predict, execute"
```

---

### Phase 5 Verification Checkpoint

- [ ] Run all Phase 5 tests:

```bash
pytest tests/test_scanner.py tests/test_bankroll.py tests/test_execute.py tests/test_resolve.py tests/test_postmortem_writer.py -v
```

Expected: ~28 passed.

- [ ] Smoke test the scanner CLI:

```bash
python scanner.py --top 3 --json
```

Expected: valid JSON list of 3 (or fewer) markets.

---

# Phase 6 — Dashboard (Read-Only)

### Task 6.1: Data loader

**Files:**
- Create: `dashboard/data_loader.py`
- Test: `tests/test_dashboard_data_loader.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_dashboard_data_loader.py
"""Tests for dashboard data loader."""
import json
import os

import pytest

from dashboard.data_loader import (
    get_kpis,
    get_open_positions,
    get_recent_activity,
    get_closed_trades,
    get_all_predictions,
    get_failure_summary,
)
from scripts.calibration import log_prediction, record_resolution
from scripts.log_paths import trades_path, ensure_current_month_dir
import position_registry
import bankroll


def _write_trade(row):
    ensure_current_month_dir()
    with open(trades_path(), "a") as f:
        f.write(json.dumps(row) + "\n")


def test_get_kpis_with_no_data(tmp_logs):
    kpis = get_kpis()
    assert kpis["bankroll"] == 10000.0
    assert kpis["open_count"] == 0
    assert kpis["status"] in ("Running", "Stopped")


def test_get_kpis_reflects_stop_file(tmp_logs):
    open("STOP", "w").close()
    assert get_kpis()["status"] == "Stopped"


def test_get_open_positions_returns_registry_rows(tmp_logs):
    position_registry.add_position(
        market_id="m1", question="Will Fed cut?", side="YES",
        entry_price=0.5, size=100, p_model_at_entry=0.65,
        expires_at="2026-12-31T00:00:00Z",
    )
    positions = get_open_positions()
    assert len(positions) == 1
    assert positions[0]["market_id"] == "m1"


def test_get_recent_activity_blends_predictions_and_trades(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    _write_trade({"market_id": "m1", "status": "PLACED",
                  "side": "YES", "size": 100, "logged_at": "2026-04-17T10:00:00Z"})
    activity = get_recent_activity(limit=10)
    assert len(activity) >= 2
    types = [a["type"] for a in activity]
    assert "PRED" in types
    assert "TRADE" in types


def test_get_closed_trades_filters_resolved(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    record_resolution("m1", outcome=1)
    closed = get_closed_trades()
    assert len(closed) == 1
    assert closed[0]["outcome"] == 1


def test_get_all_predictions_returns_traded_and_skipped(tmp_logs):
    log_prediction({
        "market_id": "m1", "question": "Q?", "p_model": 0.7, "p_market": 0.5,
        "edge": 0.2, "side": "YES", "confidence": "HIGH", "sources_used": 10,
        "skip_trade": False,
    })
    log_prediction({
        "market_id": "m2", "question": "Q2?", "p_model": 0.51, "p_market": 0.5,
        "edge": 0.01, "side": "YES", "confidence": "VERY_LOW", "sources_used": 3,
        "skip_trade": True, "skip_reason": "LOW_CONFIDENCE",
    })
    rows = get_all_predictions()
    assert len(rows) == 2
    assert any(r.get("skip_trade") for r in rows)


def test_get_failure_summary_parses_log(tmp_logs):
    os.makedirs("references", exist_ok=True)
    with open("references/failure_log.md", "w") as f:
        f.write("# Failure Log\n\n"
                "| Date | Market | Predicted | Outcome | Loss | Category | Lesson |\n"
                "|------|--------|-----------|---------|------|----------|--------|\n"
                "| 2026-04-12 | GPT-5 by May? | 0.78 | 0 | -250 | bad_prediction | hype anchored |\n"
                "| 2026-04-10 | EU vote | 0.61 | 0 | -150 | external_shock | last-minute opposition |\n")
    summary = get_failure_summary()
    assert summary["total"] == 2
    assert "bad_prediction" in summary["by_category"]
    assert summary["by_category"]["bad_prediction"] == 1
    assert len(summary["recent"]) == 2
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_dashboard_data_loader.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement the data loader**

```python
# dashboard/data_loader.py
"""Read-only adapters between bot files and dashboard view models."""
import json
import os
import re
from datetime import datetime, timezone
from typing import Dict, List

from scripts.log_paths import (
    predictions_path,
    trades_path,
    failure_log_path,
    current_month_dir,
)
from scripts.calibration import (
    compute_metrics,
    _iter_all_prediction_files,
    _read_jsonl as _read_jsonl_raw,
)
import position_registry
import bankroll


def _iter_trade_files() -> List[str]:
    if not os.path.isdir("logs"):
        return []
    out = []
    for entry in sorted(os.listdir("logs")):
        path = os.path.join("logs", entry, "trades.jsonl")
        if os.path.exists(path):
            out.append(path)
    return out


def _read_jsonl(path: str) -> List[Dict]:
    return _read_jsonl_raw(path)


def _bot_status() -> str:
    if os.path.exists("STOP"):
        return "Stopped"
    return "Running"


def get_kpis() -> Dict:
    state = bankroll.load_state()
    metrics = compute_metrics()
    open_positions = position_registry.load_active_positions()
    return {
        "bankroll": state["bankroll"],
        "peak_bankroll": state["peak_bankroll"],
        "today_pnl": -state["daily_loss"],   # daily_loss is positive when losing
        "win_rate": metrics["win_rate"],
        "brier_score": metrics["brier_score"],
        "open_count": len(open_positions),
        "max_open": 15,
        "status": _bot_status(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def get_open_positions() -> List[Dict]:
    positions = list(position_registry.load_active_positions().values())
    positions.sort(key=lambda p: p.get("entered_at", ""), reverse=True)
    return positions


def get_recent_activity(limit: int = 10) -> List[Dict]:
    events = []
    for path in _iter_all_prediction_files():
        for r in _read_jsonl(path):
            events.append({
                "type": "PRED",
                "ts": r.get("logged_at", ""),
                "market_id": r.get("market_id"),
                "question": r.get("question"),
                "summary": (
                    f"p={int(r['p_model']*100)}% (edge {r.get('edge', 0)*100:+.1f}%) → "
                    f"{'SKIP' if r.get('skip_trade') else r.get('side')}"
                ),
            })
    for path in _iter_trade_files():
        for r in _read_jsonl(path):
            events.append({
                "type": "TRADE",
                "ts": r.get("logged_at", ""),
                "market_id": r.get("market_id"),
                "question": r.get("question"),
                "summary": f"{r.get('status')} {r.get('side', '')} size {r.get('size', 0)}",
            })
    events.sort(key=lambda e: e["ts"], reverse=True)
    return events[:limit]


def get_closed_trades() -> List[Dict]:
    out = []
    for path in _iter_all_prediction_files():
        for r in _read_jsonl(path):
            if r.get("outcome") is not None:
                out.append(r)
    out.sort(key=lambda r: r.get("resolved_at", ""), reverse=True)
    return out


def get_all_predictions() -> List[Dict]:
    out = []
    for path in _iter_all_prediction_files():
        out.extend(_read_jsonl(path))
    out.sort(key=lambda r: r.get("logged_at", ""), reverse=True)
    return out


_FAILURE_ROW_RE = re.compile(
    r"^\|\s*(?P<date>\d{4}-\d{2}-\d{2})\s*\|"
    r"\s*(?P<question>[^|]+)\|"
    r"\s*(?P<predicted>[\d.]+)\s*\|"
    r"\s*(?P<outcome>\d+)\s*\|"
    r"\s*(?P<loss>-?[\d.]+)\s*\|"
    r"\s*(?P<category>[a-z_]+)\s*\|"
    r"\s*(?P<lesson>[^|]+)\|\s*$"
)


def get_failure_summary() -> Dict:
    path = failure_log_path()
    if not os.path.exists(path):
        return {"total": 0, "by_category": {}, "recent": []}
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            m = _FAILURE_ROW_RE.match(line.strip())
            if not m:
                continue
            rows.append({
                "date": m.group("date"),
                "question": m.group("question").strip(),
                "predicted": float(m.group("predicted")),
                "outcome": int(m.group("outcome")),
                "loss": float(m.group("loss")),
                "category": m.group("category"),
                "lesson": m.group("lesson").strip(),
            })
    by_cat = {}
    for r in rows:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    rows.sort(key=lambda r: r["date"], reverse=True)
    return {"total": len(rows), "by_category": by_cat, "recent": rows[:20]}
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_dashboard_data_loader.py -v
```

Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add dashboard/data_loader.py tests/test_dashboard_data_loader.py
git commit -m "feat(dashboard): add data loader for KPIs, positions, activity, failures"
```

---

### Task 6.2: Dashboard server with smart-cached routes

**Files:**
- Create: `dashboard/server.py`
- Test: `tests/test_dashboard_routes.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_dashboard_routes.py
"""Tests for dashboard FastAPI routes (read-only views)."""
import os

import pytest
from fastapi.testclient import TestClient

from dashboard.server import app


@pytest.fixture
def client(tmp_logs):
    return TestClient(app)


def test_overview_returns_html(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "PolyBot" in r.text


def test_positions_route(client):
    r = client.get("/positions")
    assert r.status_code == 200
    assert "Open Positions" in r.text or "open positions" in r.text.lower()


def test_history_route(client):
    r = client.get("/history")
    assert r.status_code == 200


def test_predictions_route(client):
    r = client.get("/predictions")
    assert r.status_code == 200


def test_failures_route(client):
    r = client.get("/failures")
    assert r.status_code == 200


def test_kpis_json_endpoint(client):
    r = client.get("/api/kpis")
    assert r.status_code == 200
    body = r.json()
    assert "bankroll" in body
    assert "status" in body


def test_etag_returns_304_on_match(client):
    r1 = client.get("/api/kpis")
    etag = r1.headers.get("etag")
    assert etag
    r2 = client.get("/api/kpis", headers={"If-None-Match": etag})
    assert r2.status_code == 304
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_dashboard_routes.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement the server**

```python
# dashboard/server.py
"""FastAPI server for the PolyBot dashboard. Read-only in Phase 1."""
import hashlib
import json
import os
from pathlib import Path

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from dashboard.data_loader import (
    get_kpis,
    get_open_positions,
    get_recent_activity,
    get_closed_trades,
    get_all_predictions,
    get_failure_summary,
)

BASE_DIR = Path(__file__).parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))

app = FastAPI(title="PolyBot Dashboard")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def _etag(payload) -> str:
    raw = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _maybe_304(request: Request, payload):
    etag = _etag(payload)
    inm = request.headers.get("if-none-match")
    if inm == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    return JSONResponse(content=payload, headers={"ETag": etag})


@app.get("/", response_class=HTMLResponse)
def overview(request: Request):
    return TEMPLATES.TemplateResponse("overview.html", {
        "request": request,
        "kpis": get_kpis(),
        "activity": get_recent_activity(10),
    })


@app.get("/positions", response_class=HTMLResponse)
def positions(request: Request):
    return TEMPLATES.TemplateResponse("positions.html", {
        "request": request,
        "kpis": get_kpis(),
        "positions": get_open_positions(),
    })


@app.get("/history", response_class=HTMLResponse)
def history(request: Request):
    return TEMPLATES.TemplateResponse("history.html", {
        "request": request,
        "kpis": get_kpis(),
        "trades": get_closed_trades(),
    })


@app.get("/predictions", response_class=HTMLResponse)
def predictions(request: Request):
    return TEMPLATES.TemplateResponse("predictions.html", {
        "request": request,
        "kpis": get_kpis(),
        "predictions": get_all_predictions(),
    })


@app.get("/failures", response_class=HTMLResponse)
def failures(request: Request):
    return TEMPLATES.TemplateResponse("failures.html", {
        "request": request,
        "kpis": get_kpis(),
        "summary": get_failure_summary(),
    })


@app.get("/api/kpis")
def api_kpis(request: Request):
    return _maybe_304(request, get_kpis())


@app.get("/api/positions")
def api_positions(request: Request):
    return _maybe_304(request, get_open_positions())


@app.get("/api/activity")
def api_activity(request: Request):
    return _maybe_304(request, get_recent_activity(20))
```

- [ ] **Step 4: Create the templates and static stubs (minimal so tests pass)**

```bash
mkdir -p dashboard/templates dashboard/static
```

Write `dashboard/templates/base.html`:

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>PolyBot Dashboard</title>
  <script src="https://unpkg.com/htmx.org@2.0.2"></script>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <link rel="stylesheet" href="/static/styles.css">
</head>
<body>
  <header class="topstrip" hx-get="/api/kpis" hx-trigger="every 30s" hx-swap="none">
    <span class="brand">PolyBot</span>
    <span class="kpi"><label>Bankroll</label> {{ kpis.bankroll }}</span>
    <span class="kpi"><label>Today</label> {{ kpis.today_pnl }}</span>
    <span class="kpi"><label>Win %</label>
      {% if kpis.win_rate is not none %}{{ '%.1f'|format(kpis.win_rate * 100) }}{% else %}—{% endif %}
    </span>
    <span class="kpi"><label>Brier</label>
      {% if kpis.brier_score is not none %}{{ '%.3f'|format(kpis.brier_score) }}{% else %}—{% endif %}
    </span>
    <span class="kpi"><label>Open</label> {{ kpis.open_count }} / {{ kpis.max_open }}</span>
    <span class="status status-{{ kpis.status|lower }}">{{ kpis.status }}</span>
  </header>
  <nav class="tabs">
    <a href="/">Overview</a>
    <a href="/positions">Open Positions</a>
    <a href="/history">History</a>
    <a href="/predictions">Predictions</a>
    <a href="/failures">Failures</a>
  </nav>
  <main>
    {% block content %}{% endblock %}
  </main>
  <script src="/static/charts.js"></script>
</body>
</html>
```

Write each tab template (minimal skeletons; expand later):

```html
<!-- dashboard/templates/overview.html -->
{% extends "base.html" %}
{% block content %}
<section>
  <h1>Overview</h1>
  <h2>Recent Activity</h2>
  <ul class="activity">
    {% for a in activity %}
      <li>
        <span class="ts">{{ a.ts }}</span>
        <span class="type type-{{ a.type|lower }}">{{ a.type }}</span>
        <span class="summary">{{ a.summary }}</span>
        — {{ a.question }}
      </li>
    {% endfor %}
  </ul>
</section>
{% endblock %}
```

```html
<!-- dashboard/templates/positions.html -->
{% extends "base.html" %}
{% block content %}
<section>
  <h1>Open Positions</h1>
  <table>
    <thead><tr><th>Market</th><th>Side</th><th>Entry</th><th>Size</th><th>p_model</th><th>Days</th></tr></thead>
    <tbody>
      {% for p in positions %}
      <tr>
        <td>{{ p.question }}</td>
        <td>{{ p.side }}</td>
        <td>{{ p.entry_price }}</td>
        <td>{{ p.size }}</td>
        <td>{{ p.p_model_at_entry }}</td>
        <td>{{ p.entered_at }}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</section>
{% endblock %}
```

```html
<!-- dashboard/templates/history.html -->
{% extends "base.html" %}
{% block content %}
<section>
  <h1>Closed Trades</h1>
  <table>
    <thead><tr><th>Date</th><th>Market</th><th>Side</th><th>p_model</th><th>Outcome</th></tr></thead>
    <tbody>
      {% for t in trades %}
      <tr>
        <td>{{ t.resolved_at }}</td>
        <td>{{ t.question }}</td>
        <td>{{ t.side }}</td>
        <td>{{ t.p_model }}</td>
        <td>{{ t.outcome }}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</section>
{% endblock %}
```

```html
<!-- dashboard/templates/predictions.html -->
{% extends "base.html" %}
{% block content %}
<section>
  <h1>All Predictions</h1>
  <table>
    <thead><tr><th>When</th><th>Market</th><th>p_model</th><th>p_market</th><th>Edge</th><th>Action</th></tr></thead>
    <tbody>
      {% for r in predictions %}
      <tr>
        <td>{{ r.logged_at }}</td>
        <td>{{ r.question }}</td>
        <td>{{ r.p_model }}</td>
        <td>{{ r.p_market }}</td>
        <td>{{ r.edge }}</td>
        <td>{% if r.skip_trade %}SKIPPED ({{ r.skip_reason }}){% else %}{{ r.side }}{% endif %}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</section>
{% endblock %}
```

```html
<!-- dashboard/templates/failures.html -->
{% extends "base.html" %}
{% block content %}
<section>
  <h1>Failure Analysis</h1>
  <p>Total: {{ summary.total }}</p>
  <h2>By category</h2>
  <ul>
    {% for cat, n in summary.by_category.items() %}
      <li>{{ cat }} — {{ n }}</li>
    {% endfor %}
  </ul>
  <h2>Recent</h2>
  <table>
    <thead><tr><th>Date</th><th>Market</th><th>Predicted</th><th>Outcome</th><th>Loss</th><th>Category</th><th>Lesson</th></tr></thead>
    <tbody>
      {% for r in summary.recent %}
      <tr>
        <td>{{ r.date }}</td>
        <td>{{ r.question }}</td>
        <td>{{ r.predicted }}</td>
        <td>{{ r.outcome }}</td>
        <td>{{ r.loss }}</td>
        <td>{{ r.category }}</td>
        <td>{{ r.lesson }}</td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
</section>
{% endblock %}
```

Write `dashboard/static/styles.css`:

```css
body { font-family: system-ui, sans-serif; margin: 0; background: #0e1116; color: #e6edf3; }
.topstrip { display: flex; gap: 1.5rem; padding: 0.75rem 1rem; background: #161b22; border-bottom: 1px solid #30363d; align-items: center; }
.brand { font-weight: bold; font-size: 1.1rem; color: #58a6ff; }
.kpi { display: flex; flex-direction: column; font-size: 0.9rem; }
.kpi label { color: #8b949e; font-size: 0.75rem; text-transform: uppercase; }
.status { padding: 0.25rem 0.5rem; border-radius: 4px; font-weight: bold; font-size: 0.85rem; }
.status-running { background: #238636; color: white; }
.status-stopped { background: #da3633; color: white; }
.tabs { display: flex; gap: 1rem; padding: 0.5rem 1rem; background: #0d1117; border-bottom: 1px solid #21262d; }
.tabs a { color: #58a6ff; text-decoration: none; padding: 0.25rem 0.5rem; }
.tabs a:hover { background: #21262d; border-radius: 4px; }
main { padding: 1rem; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 0.5rem; border-bottom: 1px solid #21262d; text-align: left; }
th { background: #161b22; }
.activity li { padding: 0.5rem 0; border-bottom: 1px solid #21262d; }
.type { display: inline-block; padding: 0 0.4rem; border-radius: 3px; font-size: 0.75rem; margin: 0 0.5rem; }
.type-pred { background: #1f6feb; color: white; }
.type-trade { background: #238636; color: white; }
```

Write `dashboard/static/charts.js`:

```javascript
// Charts will be wired up in a later iteration. Keep file present so the
// <script> tag in base.html doesn't 404.
console.log("PolyBot dashboard loaded");
```

- [ ] **Step 5: Run test to verify it passes**

```bash
pytest tests/test_dashboard_routes.py -v
```

Expected: 7 passed.

- [ ] **Step 6: Commit**

```bash
git add dashboard/server.py dashboard/templates/ dashboard/static/ tests/test_dashboard_routes.py
git commit -m "feat(dashboard): FastAPI server, 5 read-only tabs, ETag caching"
```

---

### Task 6.3: Dashboard launcher

**Files:**
- Create: `run_dashboard.py`

- [ ] **Step 1: Implement the launcher**

```python
# run_dashboard.py
"""Launch the PolyBot dashboard at http://127.0.0.1:8080 (localhost only)."""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("dashboard.server:app", host="127.0.0.1", port=8080, reload=False)
```

- [ ] **Step 2: Smoke-test manually**

```bash
python run_dashboard.py &
sleep 2
curl -s http://127.0.0.1:8080/api/kpis | head -20
kill %1
```

Expected: JSON KPIs response.

- [ ] **Step 3: Commit**

```bash
git add run_dashboard.py
git commit -m "feat(dashboard): add launcher binding to 127.0.0.1:8080"
```

---

### Phase 6 Verification Checkpoint

- [ ] Run all dashboard tests:

```bash
pytest tests/test_dashboard_data_loader.py tests/test_dashboard_routes.py -v
```

Expected: 14 passed.

- [ ] Run the dashboard manually and visit each tab in a browser:

```bash
python run_dashboard.py
# Open http://127.0.0.1:8080 in browser
# Click through Overview / Open Positions / History / Predictions / Failures
```

Expected: every tab renders without error (may be empty if no data).

---

# Phase 7 — Dashboard Controls

### Task 7.1: Controls module (write-side actions)

**Files:**
- Create: `dashboard/controls.py`
- Test: `tests/test_dashboard_controls.py`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_dashboard_controls.py
"""Tests for dashboard control actions."""
import json
import os
import time

import pytest
from freezegun import freeze_time

from dashboard.controls import (
    stop_bot,
    resume_bot,
    request_force_scan,
    enqueue_close_position,
    PENDING_ACTIONS_PATH,
    TRIGGER_NOW_PATH,
    STOP_PATH,
    SCAN_RATELIMIT_SECONDS,
    is_scan_rate_limited,
)


def test_stop_bot_creates_stop_file(tmp_logs):
    stop_bot()
    assert os.path.exists(STOP_PATH)


def test_resume_bot_removes_stop_file(tmp_logs):
    open(STOP_PATH, "w").close()
    resume_bot()
    assert not os.path.exists(STOP_PATH)


def test_resume_bot_noop_when_stop_absent(tmp_logs):
    resume_bot()  # should not raise
    assert not os.path.exists(STOP_PATH)


def test_request_force_scan_creates_trigger_file(tmp_logs):
    request_force_scan()
    assert os.path.exists(TRIGGER_NOW_PATH)


def test_force_scan_rate_limited(tmp_logs):
    with freeze_time("2026-04-17 10:00:00"):
        request_force_scan()
        assert is_scan_rate_limited() is True

    with freeze_time("2026-04-17 10:05:00"):
        # Still within 10-minute window
        assert is_scan_rate_limited() is True

    with freeze_time("2026-04-17 10:11:00"):
        assert is_scan_rate_limited() is False


def test_enqueue_close_position_appends_jsonl(tmp_logs):
    enqueue_close_position(market_id="m1", reason="manual review")
    enqueue_close_position(market_id="m2", reason="bad signal")
    with open(PENDING_ACTIONS_PATH) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    assert len(rows) == 2
    assert rows[0]["action"] == "close_position"
    assert rows[0]["market_id"] == "m1"
    assert rows[1]["market_id"] == "m2"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_dashboard_controls.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement controls**

```python
# dashboard/controls.py
"""Write-side actions invoked from the dashboard UI."""
import json
import os
from datetime import datetime, timezone

STOP_PATH = "STOP"
TRIGGER_NOW_PATH = "TRIGGER_NOW"
PENDING_ACTIONS_PATH = "logs/pending_actions.jsonl"
SCAN_RATELIMIT_SECONDS = 600   # 10 minutes


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def stop_bot() -> None:
    with open(STOP_PATH, "w", encoding="utf-8") as f:
        f.write(_utc_now())


def resume_bot() -> None:
    if os.path.exists(STOP_PATH):
        os.remove(STOP_PATH)


def is_scan_rate_limited() -> bool:
    if not os.path.exists(TRIGGER_NOW_PATH):
        return False
    age = datetime.now(timezone.utc).timestamp() - os.path.getmtime(TRIGGER_NOW_PATH)
    return age < SCAN_RATELIMIT_SECONDS


def request_force_scan() -> None:
    with open(TRIGGER_NOW_PATH, "w", encoding="utf-8") as f:
        f.write(_utc_now())


def enqueue_close_position(market_id: str, reason: str) -> None:
    os.makedirs(os.path.dirname(PENDING_ACTIONS_PATH), exist_ok=True)
    row = {
        "action": "close_position",
        "market_id": market_id,
        "reason": reason,
        "requested_at": _utc_now(),
    }
    with open(PENDING_ACTIONS_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
```

- [ ] **Step 4: Run test to verify it passes**

```bash
pytest tests/test_dashboard_controls.py -v
```

Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add dashboard/controls.py tests/test_dashboard_controls.py
git commit -m "feat(dashboard): add controls (stop/resume/force-scan/close-position)"
```

---

### Task 7.2: Wire controls into the server

**Files:**
- Modify: `dashboard/server.py`
- Test: `tests/test_dashboard_routes.py` (extend)

- [ ] **Step 1: Add control-route tests**

Append to `tests/test_dashboard_routes.py`:

```python
def test_stop_endpoint_creates_file(client, tmp_logs):
    r = client.post("/api/control/stop")
    assert r.status_code == 200
    assert os.path.exists("STOP")


def test_resume_endpoint_removes_file(client, tmp_logs):
    open("STOP", "w").close()
    r = client.post("/api/control/resume")
    assert r.status_code == 200
    assert not os.path.exists("STOP")


def test_force_scan_endpoint_creates_trigger(client, tmp_logs):
    r = client.post("/api/control/force-scan")
    assert r.status_code == 200
    assert os.path.exists("TRIGGER_NOW")


def test_force_scan_rate_limited_returns_429(client, tmp_logs):
    client.post("/api/control/force-scan")
    r2 = client.post("/api/control/force-scan")
    assert r2.status_code == 429


def test_close_position_endpoint_enqueues(client, tmp_logs):
    r = client.post("/api/control/close-position",
                    json={"market_id": "m1", "reason": "manual review"})
    assert r.status_code == 200
    assert os.path.exists("logs/pending_actions.jsonl")
```

- [ ] **Step 2: Run new tests to verify they fail**

```bash
pytest tests/test_dashboard_routes.py -k control -v
```

Expected: 5 failures (404/405 — routes not present).

- [ ] **Step 3: Add control routes to server.py**

Append at the bottom of `dashboard/server.py`:

```python
from fastapi import HTTPException
from pydantic import BaseModel

from dashboard import controls


class ClosePositionBody(BaseModel):
    market_id: str
    reason: str = ""


@app.post("/api/control/stop")
def control_stop():
    controls.stop_bot()
    return {"ok": True}


@app.post("/api/control/resume")
def control_resume():
    controls.resume_bot()
    return {"ok": True}


@app.post("/api/control/force-scan")
def control_force_scan():
    if controls.is_scan_rate_limited():
        raise HTTPException(status_code=429, detail="Force scan rate-limited (10 min cooldown)")
    controls.request_force_scan()
    return {"ok": True}


@app.post("/api/control/close-position")
def control_close_position(body: ClosePositionBody):
    controls.enqueue_close_position(market_id=body.market_id, reason=body.reason)
    return {"ok": True}
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_dashboard_routes.py -v
```

Expected: 12 passed (7 from Phase 6 + 5 new).

- [ ] **Step 5: Add UI buttons to the topstrip**

Replace the `<header class="topstrip" ...>` block in `dashboard/templates/base.html` with:

```html
<header class="topstrip">
  <span class="brand">PolyBot</span>
  <span class="kpi"><label>Bankroll</label> {{ kpis.bankroll }}</span>
  <span class="kpi"><label>Today</label> {{ kpis.today_pnl }}</span>
  <span class="kpi"><label>Win %</label>
    {% if kpis.win_rate is not none %}{{ '%.1f'|format(kpis.win_rate * 100) }}{% else %}—{% endif %}
  </span>
  <span class="kpi"><label>Brier</label>
    {% if kpis.brier_score is not none %}{{ '%.3f'|format(kpis.brier_score) }}{% else %}—{% endif %}
  </span>
  <span class="kpi"><label>Open</label> {{ kpis.open_count }} / {{ kpis.max_open }}</span>
  <span class="status status-{{ kpis.status|lower }}">{{ kpis.status }}</span>
  <span class="controls">
    {% if kpis.status == "Running" %}
      <button hx-post="/api/control/stop" hx-confirm="Stop the bot? It will halt on next scheduled run." hx-swap="none">Stop Bot</button>
    {% else %}
      <button hx-post="/api/control/resume" hx-confirm="Resume the bot?" hx-swap="none">Resume Bot</button>
    {% endif %}
    <button hx-post="/api/control/force-scan" hx-confirm="Force a manual scan? (rate limited to once per 10 min)" hx-swap="none">Force Scan</button>
  </span>
</header>
```

- [ ] **Step 6: Add a Close button to the positions table**

Replace the row in `dashboard/templates/positions.html` with:

```html
<tr>
  <td>{{ p.question }}</td>
  <td>{{ p.side }}</td>
  <td>{{ p.entry_price }}</td>
  <td>{{ p.size }}</td>
  <td>{{ p.p_model_at_entry }}</td>
  <td>{{ p.entered_at }}</td>
  <td>
    <button
      hx-post="/api/control/close-position"
      hx-vals='{"market_id": "{{ p.market_id }}", "reason": "manual"}'
      hx-confirm="Queue manual close for {{ p.question }}?"
      hx-ext="json-enc"
      hx-swap="none">Close</button>
  </td>
</tr>
```

Add to base.html `<head>`:

```html
<script src="https://unpkg.com/htmx.org@2.0.2/dist/ext/json-enc.js"></script>
```

And to the `<body>` add `hx-ext="json-enc"` so close-position posts as JSON:

```html
<body hx-ext="json-enc">
```

- [ ] **Step 7: Commit**

```bash
git add dashboard/server.py dashboard/templates/base.html dashboard/templates/positions.html tests/test_dashboard_routes.py
git commit -m "feat(dashboard): wire Stop/Resume/Force-Scan/Close controls into UI"
```

---

### Task 7.3: Skill consumes pending_actions on next run

**Files:**
- Modify: `.claude/skills/polybot-run/SKILL.md`

- [ ] **Step 1: Update the SKILL.md pre-flight section**

Find the "Process pending manual actions (Phase 7+)" bullet under "Pre-flight" and replace with:

```markdown
6. Process pending manual actions:
   - Read `logs/pending_actions.jsonl` if it exists.
   - For each row of `action: close_position`:
     a. Look up the position in `position_registry.load_active_positions()`.
     b. If found, place a closing order via the active client:
        ```python
        from clients.factory import get_client
        client = get_client()
        # For Manifold, closing is selling — opposite side, full size.
        opposite = "NO" if pos["side"] == "YES" else "YES"
        client.place_order(market_id, opposite, pos["size"])
        ```
     c. Call `position_registry.remove_position(market_id, reason="manual_close")`.
     d. Append a row to the current month's `trades.jsonl` with status `"MANUAL_CLOSE"`.
   - When all rows processed, delete `logs/pending_actions.jsonl`.
```

- [ ] **Step 2: Commit**

```bash
git add .claude/skills/polybot-run/SKILL.md
git commit -m "feat(skill): consume pending_actions queue during pre-flight"
```

---

### Phase 7 Verification Checkpoint

- [ ] Run all dashboard tests:

```bash
pytest tests/test_dashboard_data_loader.py tests/test_dashboard_routes.py tests/test_dashboard_controls.py -v
```

Expected: 25 passed.

- [ ] Manually exercise each control:

```bash
python run_dashboard.py &
sleep 2
curl -X POST http://127.0.0.1:8080/api/control/stop
test -f STOP && echo "STOP created"
curl -X POST http://127.0.0.1:8080/api/control/resume
test ! -f STOP && echo "STOP removed"
curl -X POST http://127.0.0.1:8080/api/control/force-scan
test -f TRIGGER_NOW && echo "TRIGGER_NOW created"
curl -X POST http://127.0.0.1:8080/api/control/force-scan
# Expect 429 from rate limit
kill %1
rm -f TRIGGER_NOW
```

Expected output: each test echo prints; second force-scan returns HTTP 429.

---

# Final Verification

- [ ] **Step 1: Run the entire test suite**

```bash
pytest -v
```

Expected: ~70 tests, all green.

- [ ] **Step 2: Verify directory structure matches spec**

```bash
ls .claude/skills/polybot-run/SKILL.md
ls clients/{base,manifold,polymarket,factory}.py
ls position_registry.py rotate_logs.py bankroll.py
ls scripts/{reddit_fetch,rss_fetch,calibration,log_paths,postmortem_writer,validate_risk}.py
ls dashboard/{server,data_loader,controls}.py
ls dashboard/templates/{base,overview,positions,history,predictions,failures}.html
ls run_dashboard.py
```

Expected: every path exists.

- [ ] **Step 3: Verify deletions**

```bash
test ! -f research.py && echo "research.py removed"
test ! -f predict.py && echo "predict.py removed"
test ! -f compound.py && echo "compound.py removed"
test ! -d cookies && echo "cookies/ removed"
test ! -d scripts/sources && echo "scripts/sources/ removed"
```

Expected: every echo prints.

- [ ] **Step 4: End-to-end smoke run (no live trades)**

Set `PLATFORM=manifold` and an empty MANIFOLD_API_KEY (read-only mode):

```bash
export PLATFORM=manifold
unset MANIFOLD_API_KEY    # ensures we cannot accidentally place a real bet

python scanner.py --top 3 --json > /tmp/scan.json
cat /tmp/scan.json
python scripts/reddit_fetch.py --question "Will the Fed cut rates this year?" --limit 2 > /tmp/reddit.json
python scripts/rss_fetch.py --question "Will the Fed cut rates this year?" --limit 3 > /tmp/rss.json
python rotate_logs.py
python resolve.py
```

Expected: each command exits 0; logs/ and references/ contain expected files.

- [ ] **Step 5: Schedule the skill**

Run inside Claude Code:

```
/schedule "Run polybot-run skill" --cron "0 */6 * * *"
/schedule "Run python resolve.py and python rotate_logs.py" --cron "0 9 * * *"
```

Expected: both scheduled triggers visible in `/schedule list`.

---

## Self-Review Notes

**Spec coverage check:**
- §3 Scanner → Task 5.1 ✓
- §4 Data Gathering → Tasks 3.1, 3.2 ✓ (Exa + WebFetch live in skill text only — Task 5.6)
- §5 Reasoning → Task 5.6 (skill prompt) ✓
- §6 Risk Check → uses unchanged validate_risk.py via Task 5.3 ✓
- §7 Execution + Platform Abstraction → Tasks 2.1-2.4, 5.3 ✓
- §8 Logging & Calibration → Tasks 4.1, 4.2, 4.3 ✓
- §9 Duplicate Prevention → Task 2.5 ✓
- §10 Calibration & Improvement Loop → Tasks 5.4, 5.5, 5.6 ✓
- §11 Skill File & Scheduling → Task 5.6 + Final Verification Step 5 ✓
- §12 File Layout → mapped above ✓
- §13 Risks & Mitigations → atomic writes (2.5), slippage (5.3), STOP gate (5.3, 7.1) ✓
- §16 Local Dashboard → Tasks 6.1-6.3, 7.1-7.3 ✓

**Open items deferred to post-launch (per spec §15):**
- Polymarket implementation (stub only at launch)
- Multi-model jury
- Mid-cycle position monitoring
- Push notifications
- Backtesting harness
