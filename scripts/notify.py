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


def _compute_position_mtm():
    """Mark every open position to current market. Returns (total_pnl, details).

    Uses the AMM payout approximation — for a NO-side position bought at pe
    that paid `size` Mana, the current recoverable value is roughly
    size * (1 - live) / (1 - pe). Symmetric for YES.
    """
    import position_registry
    from clients.factory import get_client

    positions = position_registry.load_active_positions()
    if not positions:
        return 0.0, []

    client = get_client()
    total_pnl = 0.0
    details = []
    for mid, p in positions.items():
        try:
            live = float(client.get_market_price(mid))
        except Exception:
            continue
        entry = float(p.get("entry_price", 0.5))
        size = float(p.get("size", 0.0))
        side = p.get("side", "YES")
        if side == "NO" and entry < 1:
            value = size * (1 - live) / (1 - entry)
        elif side == "YES" and entry > 0:
            value = size * live / entry
        else:
            value = size
        pnl = value - size
        total_pnl += pnl
        details.append({
            "question": p.get("question", mid),
            "side": side, "size": size,
            "entry": entry, "live": live,
            "pnl": pnl,
        })
    return total_pnl, details


def notify_daily_digest() -> bool:
    """Rich daily status: bankroll Δ, unrealized P&L, exposure, pending, cooldowns."""
    import json
    import position_registry

    try:
        with open("state/bankroll.json", "r", encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        st = dict(bankroll=0.0, peak_bankroll=0.0, current_exposure=0.0, daily_loss=0.0)

    bankroll = float(st.get("bankroll", 0.0))
    peak = float(st.get("peak_bankroll", bankroll))
    exposure = float(st.get("current_exposure", 0.0))
    daily_loss = float(st.get("daily_loss", 0.0))
    exposure_pct = (exposure / bankroll * 100) if bankroll else 0.0
    drawdown = bankroll - peak  # negative if we're off peak

    unrealized, details = _compute_position_mtm()
    winners = sum(1 for d in details if d["pnl"] > 0)
    losers = sum(1 for d in details if d["pnl"] < 0)

    open_n = len(position_registry.load_active_positions())

    pending_n = 0
    try:
        with open("state/pending_actions.jsonl", "r", encoding="utf-8") as f:
            pending_n = sum(1 for line in f if line.strip())
    except FileNotFoundError:
        pass

    cooldown_n = 0
    try:
        with open("state/position_cooldowns.json", "r", encoding="utf-8") as f:
            cds = json.load(f)
        active = [mid for mid in cds if position_registry.cooldown_active(mid)]
        cooldown_n = len(active)
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    # Top 3 movers by absolute P&L so the message stays scannable on a phone.
    details_sorted = sorted(details, key=lambda d: abs(d["pnl"]), reverse=True)[:3]
    movers_lines = [
        f"  {'+' if d['pnl'] >= 0 else ''}{d['pnl']:.2f}  {d['question'][:42]}"
        for d in details_sorted
    ]

    body_lines = [
        f"Bankroll M${bankroll:.2f}  peak M${peak:.2f} ({drawdown:+.2f})",
        f"Unrealized {unrealized:+.2f}  |  Realized today {-daily_loss:+.2f}",
        f"Open {open_n} ({winners}W/{losers}L)  exposure {exposure_pct:.0f}%",
        f"Pending {pending_n}  cooldowns {cooldown_n}",
    ]
    if movers_lines:
        body_lines.append("Top movers:")
        body_lines.extend(movers_lines)

    title_pnl = unrealized + (-daily_loss)
    return notify(
        title=f"PolyBot daily - P&L {title_pnl:+.2f}  bankroll M${bankroll:.0f}",
        body="\n".join(body_lines),
        priority="default",
        tags=["bar_chart"],
    )


def send_daily_digest_if_due() -> bool:
    """Send notify_daily_digest() at most once per UTC day, tracked by a marker file."""
    from datetime import datetime, timezone

    today = datetime.now(timezone.utc).date().isoformat()
    marker = "state/last_daily_digest.txt"
    try:
        with open(marker, "r", encoding="utf-8") as f:
            last = f.read().strip()
    except FileNotFoundError:
        last = ""
    if last == today:
        return False

    sent = notify_daily_digest()
    if sent:
        os.makedirs("state", exist_ok=True)
        with open(marker, "w", encoding="utf-8") as f:
            f.write(today)
    return sent


RUN_MARKER_PATH = "state/run_in_progress.marker"


def _load_run_start() -> Optional["datetime"]:
    """Read the run-start timestamp from state/run_in_progress.marker.

    CLOUD_PROMPT Step 0.5 writes the marker with `date -u +%Y-%m-%dT%H:%MZ`,
    so the file contents look like '2026-04-20T12:14Z\\n'. Returns a timezone-
    aware UTC datetime, or None if the file is missing or unparseable.
    """
    from datetime import datetime
    try:
        with open(RUN_MARKER_PATH, "r", encoding="utf-8") as f:
            raw = f.read().strip()
    except (FileNotFoundError, OSError):
        return None
    if not raw:
        return None
    try:
        # fromisoformat handles trailing 'Z' in Python 3.11+.
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def send_summary_from_state() -> bool:
    """Push an end-of-run digest covering trades from THIS routine run.

    Scope is the current run (trades with `logged_at >= marker_ts` where
    `state/run_in_progress.marker` is the start-time sentinel committed at
    Step 0.5 of CLOUD_PROMPT). If the marker is absent or malformed — e.g.
    manual CLI invocation — falls back to per-UTC-day counting.
    """
    from datetime import datetime, timezone

    import position_registry
    from scripts.log_paths import trades_path

    run_start = _load_run_start()
    today = datetime.now(timezone.utc).date().isoformat()

    def _in_scope(logged_at: str) -> bool:
        if run_start is not None:
            try:
                return datetime.fromisoformat(logged_at) >= run_start
            except (ValueError, TypeError):
                return False
        return logged_at[:10] == today

    placed = blocked = skipped = 0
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
                if not _in_scope(row.get("logged_at", "")):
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
    elif len(sys.argv) > 1 and sys.argv[1] == "--daily":
        sent = send_daily_digest_if_due()
        print("sent" if sent else "already_sent_today_or_failed")
    elif len(sys.argv) > 1 and sys.argv[1] == "--daily-force":
        sent = notify_daily_digest()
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
