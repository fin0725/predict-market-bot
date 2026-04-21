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


def test_daily_digest_skipped_when_already_sent(monkeypatch, tmp_logs, fake_urlopen):
    """Marker file ensures the rich digest fires at most once per UTC day."""
    import os
    from datetime import datetime, timezone

    monkeypatch.setenv("NTFY_TOPIC", "t")
    today = datetime.now(timezone.utc).date().isoformat()
    os.makedirs("state", exist_ok=True)
    with open("state/last_daily_digest.txt", "w") as f:
        f.write(today)

    assert notify_mod.send_daily_digest_if_due() is False
    fake_urlopen.assert_not_called()


def test_daily_digest_sends_when_new_day(monkeypatch, tmp_logs, fake_urlopen):
    import json
    import os
    from unittest.mock import MagicMock

    monkeypatch.setenv("NTFY_TOPIC", "t")
    os.makedirs("state", exist_ok=True)
    with open("state/last_daily_digest.txt", "w") as f:
        f.write("2020-01-01")  # stale
    with open("state/bankroll.json", "w") as f:
        json.dump({
            "bankroll": 1099.75, "peak_bankroll": 1200.0,
            "current_exposure": 164.97, "daily_loss": 5.0,
        }, f)

    # No open positions → no API calls, MTM is zero.
    monkeypatch.setattr("position_registry.load_active_positions", lambda: {})

    sent = notify_mod.send_daily_digest_if_due()
    assert sent is True
    fake_urlopen.assert_called_once()
    req = fake_urlopen.call_args[0][0]
    body = req.data.decode()
    assert "Bankroll M$1099.75" in body
    assert "peak M$1200.00" in body
    assert "-100.25" in body  # drawdown vs peak
    assert "Open 0" in body
    # Marker file must have advanced to today so we don't re-fire.
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    with open("state/last_daily_digest.txt") as f:
        assert f.read().strip() == today


def test_compute_position_mtm_no_side(monkeypatch, tmp_logs):
    """NO-side position should profit when live probability drops below entry."""
    from unittest.mock import MagicMock
    fake_client = MagicMock()
    fake_client.get_market_price.return_value = 0.20  # entered at 0.50, now 0.20
    monkeypatch.setattr("clients.factory.get_client", lambda: fake_client)
    monkeypatch.setattr("position_registry.load_active_positions", lambda: {
        "m1": {
            "market_id": "m1", "question": "Will X?",
            "side": "NO", "entry_price": 0.50, "size": 100.0,
        }
    })
    total, details = notify_mod._compute_position_mtm()
    # value = 100 * (1 - 0.20) / (1 - 0.50) = 160; pnl = 60
    assert len(details) == 1
    assert details[0]["pnl"] == pytest.approx(60.0)
    assert total == pytest.approx(60.0)


def test_send_summary_filters_by_run_marker(monkeypatch, tmp_logs, fake_urlopen):
    """When state/run_in_progress.marker exists, --summary counts only trades
    logged at/after the marker timestamp so the notification reflects THIS
    routine run (not the UTC day's cumulative activity)."""
    import json
    import os
    from scripts.log_paths import ensure_current_month_dir, trades_path

    ensure_current_month_dir()
    # Marker written at run start; format matches CLOUD_PROMPT Step 0.5:
    #   date -u +%Y-%m-%dT%H:%MZ > state/run_in_progress.marker
    os.makedirs("state", exist_ok=True)
    with open("state/run_in_progress.marker", "w", encoding="utf-8") as f:
        f.write("2026-04-20T12:14Z\n")

    rows = [
        # Before the marker — previous run, must NOT be counted
        {"status": "PLACED",  "logged_at": "2026-04-20T00:26:00+00:00"},
        {"status": "PLACED",  "logged_at": "2026-04-20T00:27:00+00:00"},
        # Within this run — MUST be counted
        {"status": "PLACED",  "logged_at": "2026-04-20T12:15:00+00:00"},
        {"status": "BLOCKED", "logged_at": "2026-04-20T12:16:00+00:00"},
        {"status": "SKIPPED", "logged_at": "2026-04-20T12:17:00+00:00"},
    ]
    with open(trades_path(), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    with open("state/bankroll.json", "w", encoding="utf-8") as f:
        json.dump({"bankroll": 1000.0, "current_exposure": 0.0}, f)

    monkeypatch.setenv("NTFY_TOPIC", "t")
    assert notify_mod.send_summary_from_state() is True
    req = fake_urlopen.call_args[0][0]
    assert "1 placed" in req.headers["Title"]
    body = req.data.decode()
    assert "1 blocked" in body
    assert "1 skipped" in body


def test_send_summary_falls_back_to_today_when_marker_missing(
    monkeypatch, tmp_logs, fake_urlopen
):
    """With no marker (e.g. manual CLI invocation), fall back to per-UTC-day
    counting so --summary never returns nothing useful."""
    import json
    from datetime import datetime, timezone, timedelta
    from scripts.log_paths import ensure_current_month_dir, trades_path

    ensure_current_month_dir()
    today = datetime.now(timezone.utc).date().isoformat()
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    rows = [
        {"status": "PLACED",  "logged_at": f"{today}T12:00:00+00:00"},
        {"status": "PLACED",  "logged_at": f"{today}T13:00:00+00:00"},
        {"status": "PLACED",  "logged_at": f"{yesterday}T10:00:00+00:00"},
    ]
    with open(trades_path(), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    with open("state/bankroll.json", "w", encoding="utf-8") as f:
        json.dump({"bankroll": 1000.0, "current_exposure": 0.0}, f)

    monkeypatch.setenv("NTFY_TOPIC", "t")
    assert notify_mod.send_summary_from_state() is True
    req = fake_urlopen.call_args[0][0]
    assert "2 placed" in req.headers["Title"]


def test_send_summary_ignores_malformed_marker(
    monkeypatch, tmp_logs, fake_urlopen
):
    """If the marker file is corrupt/unparseable, fall back to today-UTC
    behavior rather than raising."""
    import json
    import os
    from datetime import datetime, timezone
    from scripts.log_paths import ensure_current_month_dir, trades_path

    ensure_current_month_dir()
    os.makedirs("state", exist_ok=True)
    with open("state/run_in_progress.marker", "w", encoding="utf-8") as f:
        f.write("garbage-not-a-timestamp\n")

    today = datetime.now(timezone.utc).date().isoformat()
    with open(trades_path(), "w", encoding="utf-8") as f:
        f.write(json.dumps({"status": "PLACED", "logged_at": f"{today}T12:00:00+00:00"}) + "\n")
    with open("state/bankroll.json", "w", encoding="utf-8") as f:
        json.dump({"bankroll": 1000.0, "current_exposure": 0.0}, f)

    monkeypatch.setenv("NTFY_TOPIC", "t")
    assert notify_mod.send_summary_from_state() is True
    req = fake_urlopen.call_args[0][0]
    assert "1 placed" in req.headers["Title"]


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
