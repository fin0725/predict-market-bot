"""Tests for scripts/process_pending_actions.

The 2026-04-19 12:34Z cloud run re-opened 5 long-dated positions (M$275 total)
by processing close actions via `place_order(YES, ...)` instead of
`sell_shares()`. These tests are the guardrail that makes that specific class
of bug impossible going forward:

  1. Close actions for markets not in the registry are SKIPPED, never traded.
  2. Close actions for held markets call ONLY `sell_shares` — never
     `place_order`.
  3. Unknown action types are skipped.
  4. The pending_actions.jsonl file is deleted after a clean run.
"""
import json
import os

import pytest

from scripts import process_pending_actions as ppa
import position_registry


class _SpyClient:
    """Records every call so tests can assert sell_shares was used and
    place_order was never touched."""

    def __init__(self):
        self.sell_calls = []
        self.place_calls = []

    def sell_shares(self, market_id, side, shares=None):
        self.sell_calls.append({"market_id": market_id, "side": side, "shares": shares})
        return {"id": f"sell_{market_id}", "amount": 50.0, "isFilled": True}

    def place_order(self, *args, **kwargs):
        # Any call here during a close flow is the bug we're guarding against.
        self.place_calls.append({"args": args, "kwargs": kwargs})
        raise AssertionError(
            "process_pending_actions must never call place_order — this is "
            "the 2026-04-19 regression surface"
        )


@pytest.fixture
def spy_client(monkeypatch):
    spy = _SpyClient()
    monkeypatch.setattr(ppa, "get_client", lambda: spy)
    # Silence notifications in tests.
    monkeypatch.setattr(ppa, "notify_closed", lambda **kw: None)
    return spy


def _write_pending(rows):
    os.makedirs("state", exist_ok=True)
    with open(ppa.PENDING_PATH, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def test_close_for_held_position_calls_sell_shares(tmp_logs, spy_client):
    position_registry.add_position(
        market_id="m_held", question="Held?", side="NO",
        entry_price=0.4, size=55.0, p_model_at_entry=0.25,
        expires_at="",
    )
    _write_pending([{"action": "close_position", "market_id": "m_held",
                     "reason": "manual test close"}])

    summary = ppa.run()

    assert summary["processed"] == 1
    assert summary["skipped"] == 0
    assert spy_client.sell_calls == [{"market_id": "m_held", "side": "NO", "shares": None}]
    assert spy_client.place_calls == []
    # Registry cleared
    assert "m_held" not in position_registry.load_active_positions()
    # File deleted on clean completion
    assert not os.path.exists(ppa.PENDING_PATH)


def test_close_for_unheld_market_skips_never_trades(tmp_logs, spy_client):
    """The critical regression: 2026-04-19 bug was closing markets not in
    the registry by buying opposite side. We must SKIP and never call any
    client trading method."""
    _write_pending([
        {"action": "close_position", "market_id": "G6Lj2ccHZyp8aHzwVchb",
         "reason": "close_too_far: 1718d > 15d cap (Andrew Tate verdict)"},
        {"action": "close_position", "market_id": "tt0Uy260hp",
         "reason": "close_too_far: 257d > 15d cap (Iran regime 2026)"},
    ])

    summary = ppa.run()

    assert summary["processed"] == 0
    assert summary["skipped"] == 2
    assert spy_client.sell_calls == []
    assert spy_client.place_calls == []
    for r in summary["results"]:
        assert r["status"] == "SKIP_NOT_HELD"


def test_unknown_action_type_is_skipped(tmp_logs, spy_client):
    _write_pending([{"action": "do_something_weird", "market_id": "m1"}])

    summary = ppa.run()

    assert summary["processed"] == 0
    assert summary["skipped"] == 1
    assert summary["results"][0]["status"] == "SKIP_UNKNOWN_ACTION"
    assert spy_client.sell_calls == []


def test_mixed_held_and_unheld_processes_only_held(tmp_logs, spy_client):
    """Real-world scenario: queue has both legitimate closes and stale ones
    for already-cleaned-up markets. Must process the held one and skip the
    others."""
    position_registry.add_position(
        market_id="m_held", question="Legit close", side="YES",
        entry_price=0.6, size=40.0, p_model_at_entry=0.75, expires_at="",
    )
    _write_pending([
        {"action": "close_position", "market_id": "m_held", "reason": "legit"},
        {"action": "close_position", "market_id": "m_stale_1", "reason": "old"},
        {"action": "close_position", "market_id": "m_stale_2", "reason": "old"},
    ])

    summary = ppa.run()

    assert summary["processed"] == 1
    assert summary["skipped"] == 2
    assert len(spy_client.sell_calls) == 1
    assert spy_client.sell_calls[0]["market_id"] == "m_held"


def test_malformed_action_row_does_not_crash(tmp_logs, spy_client):
    """Missing market_id or unparseable JSON should be skipped gracefully."""
    os.makedirs("state", exist_ok=True)
    with open(ppa.PENDING_PATH, "w") as f:
        f.write('{"action": "close_position"}\n')           # missing market_id
        f.write('this is not json\n')                        # unparseable
        f.write('{"action": "close_position", "market_id": ""}\n')  # empty id

    summary = ppa.run()

    assert summary["processed"] == 0
    assert spy_client.sell_calls == []


def test_empty_file_or_missing_file_is_noop(tmp_logs, spy_client):
    # Missing file
    assert not os.path.exists(ppa.PENDING_PATH)
    summary = ppa.run()
    assert summary == {"processed": 0, "skipped": 0, "results": []}

    # Empty file
    _write_pending([])
    summary = ppa.run()
    assert summary["processed"] == 0
    assert spy_client.sell_calls == []


def test_sell_failure_keeps_action_for_retry(tmp_logs, monkeypatch):
    """If sell_shares raises, the action must stay in pending_actions.jsonl
    for the next run to retry. Never swallow a failed sell as 'done'."""
    class FailClient:
        def sell_shares(self, *a, **kw):
            raise RuntimeError("Manifold 500")
        def place_order(self, *a, **kw):
            raise AssertionError("must not buy")

    monkeypatch.setattr(ppa, "get_client", lambda: FailClient())
    monkeypatch.setattr(ppa, "notify_closed", lambda **kw: None)

    position_registry.add_position(
        market_id="m_fail", question="Fail test", side="NO",
        entry_price=0.3, size=30.0, p_model_at_entry=0.1, expires_at="",
    )
    _write_pending([{"action": "close_position", "market_id": "m_fail",
                     "reason": "retry me"}])

    summary = ppa.run()

    assert summary["processed"] == 0
    assert summary["skipped"] == 1
    assert summary["results"][0]["status"] == "SELL_FAILED"
    # Retry surface: file still there with the failed action
    assert os.path.exists(ppa.PENDING_PATH)
    with open(ppa.PENDING_PATH) as f:
        lines = [json.loads(l) for l in f if l.strip()]
    assert len(lines) == 1
    assert lines[0]["market_id"] == "m_fail"
