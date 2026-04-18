"""Tests for scanner refactor: return list, --top flag, exclude held positions."""
import json
import sys
from unittest.mock import patch

import pytest

import scanner
from position_registry import add_position


def _market(id, prob=0.5, liq=1000, vol=500, days_to_close=10):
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


def test_run_scan_excludes_do_not_trade_markets(monkeypatch, tmp_logs):
    """Markets on the structural do-not-trade list must not surface to Claude,
    even if they pass every other filter."""
    import do_not_trade
    from datetime import datetime, timezone, timedelta

    monkeypatch.setattr(scanner, "fetch_markets", lambda limit: [
        _market("mayweather"), _market("tradeable"),
    ])
    do_not_trade.add(
        "mayweather",
        reason="fight postponed past close; resolves N/A",
        until=(datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
        added_by="test",
    )
    result = scanner.run_scan(top=5)
    ids = [m["id"] for m in result]
    assert "mayweather" not in ids
    assert "tradeable" in ids


def test_diacritic_coinflip_is_blocked(monkeypatch, tmp_logs):
    """Regression: unicode-dodged novelty markets must still hit the blocklist.

    A market titled 'Däilÿ Cöin Flip - Day 888' slipped past the substring
    check on 2026-04-18 because ö/ÿ don't equal o/y under a plain .lower().
    """
    obfuscated = _market("a")
    obfuscated["question"] = "Däilÿ Cöin Flip - Day 888"
    clean = _market("b")
    clean["question"] = "Will BTC close above $80k by April 30?"
    monkeypatch.setattr(scanner, "fetch_markets", lambda limit: [obfuscated, clean])
    result = scanner.run_scan(top=5)
    ids = [m["id"] for m in result]
    assert "a" not in ids, "Unicode-dodged coin-flip market leaked past the blocklist"
    assert "b" in ids


def test_cli_top_flag(monkeypatch, tmp_logs, capsys):
    monkeypatch.setattr(scanner, "fetch_markets", lambda limit: [_market("a"), _market("b")])
    monkeypatch.setattr(sys, "argv", ["scanner.py", "--top", "1", "--json"])
    scanner.main()
    out = capsys.readouterr().out
    data = json.loads(out)
    assert isinstance(data, list)
    assert len(data) == 1
