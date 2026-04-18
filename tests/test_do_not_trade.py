"""Tests for the do_not_trade persistence module."""
from datetime import datetime, timezone, timedelta

import pytest
from freezegun import freeze_time

import do_not_trade as dnt


@pytest.fixture(autouse=True)
def _clean(tmp_logs):
    """tmp_logs already chdirs to a scratch dir — nothing else to do here."""
    yield


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def test_empty_when_no_file():
    assert dnt.load() == {}
    assert dnt.is_blocked("m1") is False


def test_add_and_is_blocked():
    until = _iso(datetime(2026, 12, 31, tzinfo=timezone.utc))
    dnt.add("m1", reason="postponed past close", until=until, added_by="test")
    assert dnt.is_blocked("m1") is True
    assert dnt.is_blocked("m2") is False


def test_add_persists_fields():
    until = _iso(datetime(2026, 12, 31, tzinfo=timezone.utc))
    dnt.add("m1", reason="resolves MKT", until=until, added_by="cloud_run_xyz")
    entries = dnt.load()
    assert entries["m1"]["reason"] == "resolves MKT"
    assert entries["m1"]["until"].startswith("2026-12-31")
    assert entries["m1"]["added_by"] == "cloud_run_xyz"
    assert entries["m1"]["skip_type"] == "structural"


@freeze_time("2026-04-19 12:00:00")
def test_expired_entries_pruned_on_load():
    past = _iso(datetime(2026, 4, 18, tzinfo=timezone.utc))
    future = _iso(datetime(2026, 5, 1, tzinfo=timezone.utc))
    dnt.add("old_m", reason="r1", until=past)
    dnt.add("fresh_m", reason="r2", until=future)
    entries = dnt.load()
    assert "old_m" not in entries
    assert "fresh_m" in entries


@freeze_time("2026-04-19 12:00:00")
def test_expired_entries_persist_after_prune():
    """After pruning, the file on disk should reflect the dropped entry."""
    past = _iso(datetime(2026, 4, 18, tzinfo=timezone.utc))
    dnt.add("old_m", reason="r", until=past)
    # First load prunes and rewrites
    dnt.load()
    # Second load sees empty state
    assert dnt.load() == {}


def test_remove_returns_true_when_present():
    dnt.add("m1", reason="r", until=_iso(datetime(2026, 12, 31, tzinfo=timezone.utc)))
    assert dnt.remove("m1") is True
    assert dnt.is_blocked("m1") is False


def test_remove_returns_false_when_absent():
    assert dnt.remove("never_added") is False


def test_add_overwrites_existing_entry():
    u1 = _iso(datetime(2026, 5, 1, tzinfo=timezone.utc))
    u2 = _iso(datetime(2026, 6, 1, tzinfo=timezone.utc))
    dnt.add("m1", reason="first", until=u1)
    dnt.add("m1", reason="second", until=u2)
    entries = dnt.load()
    assert entries["m1"]["reason"] == "second"
    assert entries["m1"]["until"].startswith("2026-06-01")


@pytest.mark.parametrize("text", [
    "fight postponed past close",
    "Fight POSTPONED to June 15",
    "event was cancelled",
    "market resolves N/A",
    "question is not applicable",
    "unresolvable without arbiter",
    "resolution criteria are ambiguous",
    "resolves MKT with unclear criteria",
    "market will resolve CANCEL",
])
def test_structural_reason_matches(text):
    assert dnt.is_structural_reason(text) is True


@pytest.mark.parametrize("text", [
    "Fewer than 8 sources gathered; edge too small",
    "confidence too low",
    "edge 2.6% below 4% floor",
    "need more research",
    "",
    None,
])
def test_epistemic_reason_does_not_match(text):
    assert dnt.is_structural_reason(text or "") is False


def test_malformed_json_file_handled():
    """Corrupt JSON on disk should not crash — treat as empty."""
    import os
    os.makedirs("state", exist_ok=True)
    with open(dnt.DO_NOT_TRADE_PATH, "w") as f:
        f.write("{not valid json}")
    assert dnt.load() == {}
