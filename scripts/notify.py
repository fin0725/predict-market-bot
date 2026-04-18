"""Push notifications via ntfy.sh — stdlib-only, no account, no new dependencies.

Reads NTFY_TOPIC from the environment. If unset, every function is a silent
no-op so local runs and tests don't spam a real topic. Transport errors are
swallowed — a notification failure must never take down the trading loop.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import List, Optional

NTFY_BASE = os.environ.get("NTFY_BASE_URL", "https://ntfy.sh")
TIMEOUT_SECONDS = 5


def _ascii_safe(text: str) -> str:
    """HTTP headers are latin-1; strip to ASCII so unicode chars (em-dashes,
    emoji, accents) don't raise UnicodeEncodeError at POST time."""
    return text.encode("ascii", "replace").decode("ascii")


def notify(
    title: str,
    body: str,
    priority: str = "default",
    tags: Optional[List[str]] = None,
) -> bool:
    """Send a push notification. Returns True if delivered, False otherwise.

    No-op when NTFY_TOPIC is missing. Swallows network errors.
    """
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return False

    url = f"{NTFY_BASE.rstrip('/')}/{topic}"
    headers = {
        "Title": _ascii_safe(title),
        "Priority": priority,
        "Content-Type": "text/plain; charset=utf-8",
    }
    if tags:
        headers["Tags"] = _ascii_safe(",".join(tags))

    req = urllib.request.Request(
        url, data=body.encode("utf-8"), method="POST", headers=headers,
    )
    try:
        urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS).read()
        return True
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError):
        return False


def notify_placed(
    question: str, side: str, entry_price: float, size: float,
    edge: Optional[float], order_id: str,
) -> bool:
    edge_str = f" · edge {edge:+.1%}" if edge is not None else ""
    return notify(
        title=f"PolyBot - Placed {side} @ {entry_price:.3f}",
        body=f"{question}\nM${size:.2f}{edge_str} · order {order_id}",
        priority="default",
        tags=["green_circle", "chart_with_upwards_trend"],
    )


def notify_closed(question: str, side: str, size: float, reason: str) -> bool:
    return notify(
        title=f"PolyBot - Closed {side} ({size:.0f})",
        body=f"{question}\n{reason}",
        priority="default",
        tags=["arrows_counterclockwise"],
    )


def notify_run_summary(
    bankroll: float, placed: int, blocked: int, skipped: int,
    exposure_pct: float, open_positions: int,
) -> bool:
    return notify(
        title=f"PolyBot run - {placed} placed, {open_positions} open",
        body=(
            f"Bankroll M${bankroll:.2f} · exposure {exposure_pct:.0f}%\n"
            f"{placed} placed · {blocked} blocked · {skipped} skipped"
        ),
        priority="low",
        tags=["robot"],
    )


def send_summary_from_state() -> bool:
    """Aggregate today's trades + current state, then push a digest."""
    from datetime import datetime, timezone

    import position_registry
    from scripts.log_paths import trades_path

    placed = blocked = skipped = 0
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        with open(trades_path(), "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("logged_at", "")[:10] != today:
                    continue
                status = row.get("status")
                if status == "PLACED":
                    placed += 1
                elif status == "BLOCKED":
                    blocked += 1
                elif status == "SKIPPED":
                    skipped += 1
    except FileNotFoundError:
        pass

    try:
        with open("state/bankroll.json", "r", encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        st = {"bankroll": 0.0, "current_exposure": 0.0}

    bankroll = float(st.get("bankroll", 0.0))
    exposure = float(st.get("current_exposure", 0.0))
    exposure_pct = (exposure / bankroll * 100) if bankroll else 0.0

    try:
        open_n = len(position_registry.load_active_positions())
    except Exception:
        open_n = 0

    return notify_run_summary(
        bankroll=bankroll,
        placed=placed, blocked=blocked, skipped=skipped,
        exposure_pct=exposure_pct, open_positions=open_n,
    )


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "--summary":
        sent = send_summary_from_state()
        print("sent" if sent else "skipped_or_failed")
    elif len(sys.argv) > 1 and sys.argv[1] == "--test":
        sent = notify(
            title="PolyBot - Test notification",
            body="ntfy.sh hookup is working.",
            priority="default",
            tags=["white_check_mark"],
        )
        print("sent" if sent else "skipped_or_failed")
    else:
        print("usage: python -m scripts.notify [--summary|--test]")
