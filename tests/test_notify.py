"""Tests for scripts/notify.py — ntfy.sh push notifications.

Transport is mocked via urllib.request.urlopen so no real HTTP is issued.
"""
from unittest.mock import MagicMock, patch

import pytest

from scripts import notify as notify_mod


@pytest.fixture
def fake_urlopen():
    with patch("scripts.notify.urllib.request.urlopen") as mock:
        mock.return_value = MagicMock(read=MagicMock(return_value=b"1"))
        yield mock


def test_notify_noop_when_topic_missing(monkeypatch, fake_urlopen):
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    assert notify_mod.notify("t", "b") is False
    fake_urlopen.assert_not_called()


def test_notify_noop_when_topic_blank(monkeypatch, fake_urlopen):
    monkeypatch.setenv("NTFY_TOPIC", "   ")
    assert notify_mod.notify("t", "b") is False
    fake_urlopen.assert_not_called()


def test_notify_posts_to_ntfy_with_headers(monkeypatch, fake_urlopen):
    monkeypatch.setenv("NTFY_TOPIC", "polybot-fin-0725")
    result = notify_mod.notify(
        "My title", "Body line",
        priority="high", tags=["robot", "warning"],
    )
    assert result is True
    fake_urlopen.assert_called_once()
    req = fake_urlopen.call_args[0][0]
    assert req.full_url == "https://ntfy.sh/polybot-fin-0725"
    assert req.get_method() == "POST"
    assert req.data == b"Body line"
    # urllib lowercases header names internally
    assert req.headers["Title"] == "My title"
    assert req.headers["Priority"] == "high"
    assert req.headers["Tags"] == "robot,warning"


def test_notify_swallows_transport_errors(monkeypatch):
    monkeypatch.setenv("NTFY_TOPIC", "t")
    import urllib.error
    with patch("scripts.notify.urllib.request.urlopen",
               side_effect=urllib.error.URLError("boom")):
        assert notify_mod.notify("t", "b") is False


def test_notify_placed_formats_correctly(monkeypatch, fake_urlopen):
    monkeypatch.setenv("NTFY_TOPIC", "t")
    notify_mod.notify_placed(
        question="Will X happen?", side="NO", entry_price=0.335,
        size=54.99, edge=0.21, order_id="Cq2cl2Nd05N9",
    )
    req = fake_urlopen.call_args[0][0]
    title = req.headers["Title"]
    assert "Placed NO @ 0.335" in title
    # Title must be latin-1 encodable — no em-dashes or other unicode slip-ins.
    title.encode("latin-1")
    body = req.data.decode()
    assert "Will X happen?" in body
    assert "M$54.99" in body
    assert "+21" in body
    assert "Cq2cl2Nd05N9" in body


def test_notify_run_summary_low_priority(monkeypatch, fake_urlopen):
    monkeypatch.setenv("NTFY_TOPIC", "t")
    notify_mod.notify_run_summary(
        bankroll=1099.75, placed=2, blocked=3, skipped=5,
        exposure_pct=40.0, open_positions=8,
    )
    req = fake_urlopen.call_args[0][0]
    assert req.headers["Priority"] == "low"
    assert "2 placed" in req.headers["Title"]
    assert "8 open" in req.headers["Title"]
    req.headers["Title"].encode("latin-1")
    body = req.data.decode()
    assert "Bankroll M$1099.75" in body
    assert "40%" in body


def test_title_sanitized_to_ascii(monkeypatch, fake_urlopen):
    """Regression: em-dashes and non-ASCII must not crash the POST."""
    monkeypatch.setenv("NTFY_TOPIC", "t")
    assert notify_mod.notify("PolyBot — café ☕", "body") is True
    req = fake_urlopen.call_args[0][0]
    req.headers["Title"].encode("latin-1")  # must not raise


def test_send_summary_from_state_reads_today_only(monkeypatch, tmp_logs, fake_urlopen):
    """Only today's trade rows should be counted in the digest."""
    import json
    from datetime import datetime, timezone, timedelta
    from scripts.log_paths import ensure_current_month_dir, trades_path

    ensure_current_month_dir()
    today = datetime.now(timezone.utc).date().isoformat()
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    rows = [
        {"status": "PLACED",  "logged_at": f"{today}T12:00:00+00:00"},
        {"status": "PLACED",  "logged_at": f"{today}T13:00:00+00:00"},
        {"status": "BLOCKED", "logged_at": f"{today}T14:00:00+00:00"},
        {"status": "SKIPPED", "logged_at": f"{today}T15:00:00+00:00"},
        # Yesterday — must NOT be counted
        {"status": "PLACED",  "logged_at": f"{yesterday}T10:00:00+00:00"},
    ]
    with open(trades_path(), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    with open("state/bankroll.json", "w", encoding="utf-8") as f:
        json.dump({"bankroll": 1000.0, "current_exposure": 400.0}, f)

    monkeypatch.setenv("NTFY_TOPIC", "t")
    sent = notify_mod.send_summary_from_state()
    assert sent is True

    req = fake_urlopen.call_args[0][0]
    assert "2 placed" in req.headers["Title"]
    body = req.data.decode()
    assert "1 blocked" in body
    assert "1 skipped" in body
