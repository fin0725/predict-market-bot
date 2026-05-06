"""
=============================================================
  PolyBot — Step 1: Market Scanner (Manifold Markets)
=============================================================
  Scans Manifold Markets API for tradeable opportunities.
  Filters by liquidity, volume, and time-to-close.
  Flags anomalies and ranks markets by estimated edge.

  Platform : Manifold Markets (api.manifold.markets)
  Mode     : Paper trading (no real money)
  Run      : python scanner.py
  Schedule : Every 15–30 minutes during active hours
=============================================================
"""

import requests
import json
import csv
import os
import unicodedata
from datetime import datetime, timezone, timedelta
from typing import List, Dict

# ─────────────────────────────────────────────
#  CONFIG — Tweak these to adjust scan behaviour
# ─────────────────────────────────────────────
CONFIG = {
    "api_base": "https://api.manifold.markets/v0",

    # Minimum total liquidity (Mana) for a market to be considered
    "min_liquidity": 500,

    # Minimum total volume (Mana)
    "min_volume": 200,

    # Markets closing more than this many days away are ignored.
    # Kept in sync with execute.py MAX_DAYS_TO_RESOLUTION — exec acts as a
    # backstop. Set 2026-04-21 to 7 after 4d window produced 0 candidates
    # on first post-lockdown run (13 slots held, no near-term markets
    # matched). Bumped 2026-05-05 to 10 after 6 consecutive runs returned
    # 1-4 candidates with 0 PLACED — wider pool gives Claude more options.
    "max_days_to_close": 10,

    # Markets closing in less than this many hours are too close — skip
    "min_hours_to_close": 6,

    # Flag a market if its probability moved by more than this in recent bets
    "anomaly_price_move_pct": 0.10,   # 10%

    # How many markets to pull per API page
    "fetch_limit": 750,

    # Output log file (CSV)
    "log_file": "logs/scan_results.csv",

    # Only scan binary (YES/NO) markets — most liquid and simple to trade
    "market_type": "BINARY",

    # Markets whose questions contain any of these keywords are blocked.
    # These are random/joke/novelty markets where no information edge exists.
    "blocked_keywords": [
        "coinflip", "coin flip", "coin-flip",
        "dice", "dice roll",
        "random", "luck", "lucky",
        "infamous person",          # joke markets with no real signal
        "will i ", "will my ",      # personal/novelty markets
    ],
}

# ─────────────────────────────────────────────
#  HELPERS
# ─────────────────────────────────────────────

def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def ms_to_dt(ms: int) -> datetime:
    """Convert a JavaScript millisecond timestamp to a UTC datetime."""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


def days_until(dt: datetime) -> float:
    delta = dt - now_utc()
    return delta.total_seconds() / 86400


def normalize_question(text: str) -> str:
    """Lowercase + strip diacritics so unicode-dodged blocklist terms still match.

    'Däilÿ Cöin Flip' → 'daily coin flip' — catches the 2026-04-18 bypass
    where a novelty market slipped past the substring match by using
    combining characters on every vowel.
    """
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower()


def hours_until(dt: datetime) -> float:
    delta = dt - now_utc()
    return delta.total_seconds() / 3600


def opportunity_score(market: Dict) -> float:
    """
    Simple ranking score combining:
      - Liquidity  (more is better)
      - Volume     (more is better)
      - Time decay (closer to resolution = more urgent signal)
      - Anomaly    (flagged markets get a bonus)

    Score is normalised — use it for ranking only, not absolute values.
    """
    liq   = market.get("totalLiquidity", 0)
    vol   = market.get("volume", 0)
    days  = market.get("days_to_close", 30)
    flag  = 1.5 if market.get("anomaly_flagged") else 1.0

    # Invert days so closer = higher score; floor at 1 to avoid division by zero
    time_score = 1 / max(days, 1)

    return round((liq * 0.4 + vol * 0.3) * time_score * flag, 4)


# ─────────────────────────────────────────────
#  API LAYER
# ─────────────────────────────────────────────

def fetch_markets(limit: int = 200) -> List[Dict]:
    """
    Pull the most recently active binary markets from Manifold API.
    Uses pagination to collect up to `limit` markets.
    """
    url    = f"{CONFIG['api_base']}/markets"
    params = {
        "sort"  : "last-bet-time",   # Most recently traded first
        "order" : "desc",
        "limit" : min(limit, 1000),
    }

    print(f"[SCAN] Fetching markets from Manifold API...")
    try:
        response = requests.get(url, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        print(f"[SCAN] Fetched {len(data)} markets from API.")
        return data
    except requests.exceptions.RequestException as e:
        print(f"[ERROR] API request failed: {e}")
        return []


# ─────────────────────────────────────────────
#  FILTER LAYER
# ─────────────────────────────────────────────

def filter_markets(markets: List[Dict]) -> List[Dict]:
    """
    Apply all filters and only keep markets worth analysing.
    """
    passed    = []
    total     = len(markets)
    rejected  = {"type": 0, "resolved": 0, "no_close": 0,
                  "too_far": 0, "too_close": 0, "liquidity": 0, "volume": 0,
                  "blocked_keyword": 0}

    for m in markets:

        # ── 0. Keyword blocklist ─────────────────────────────
        #   Normalize the question so diacritics can't dodge the filter
        #   (e.g. "Däilÿ Cöin Flip" → "daily coin flip").
        question_lower = normalize_question(m.get("question", ""))
        if any(kw in question_lower for kw in CONFIG["blocked_keywords"]):
            rejected["blocked_keyword"] += 1
            continue

        # ── 1. Binary markets only ──────────────────────────
        if m.get("outcomeType") != CONFIG["market_type"]:
            rejected["type"] += 1
            continue

        # ── 2. Skip resolved markets ────────────────────────
        if m.get("isResolved", False):
            rejected["resolved"] += 1
            continue

        # ── 3. Must have a close time ────────────────────────
        if not m.get("closeTime"):
            rejected["no_close"] += 1
            continue

        close_dt = ms_to_dt(m["closeTime"])
        days     = days_until(close_dt)
        hours    = hours_until(close_dt)

        # ── 4. Not too far away ──────────────────────────────
        if days > CONFIG["max_days_to_close"]:
            rejected["too_far"] += 1
            continue

        # ── 5. Not expiring in the next few hours ────────────
        if hours < CONFIG["min_hours_to_close"]:
            rejected["too_close"] += 1
            continue

        # ── 6. Minimum liquidity ─────────────────────────────
        if m.get("totalLiquidity", 0) < CONFIG["min_liquidity"]:
            rejected["liquidity"] += 1
            continue

        # ── 7. Minimum volume ────────────────────────────────
        if m.get("volume", 0) < CONFIG["min_volume"]:
            rejected["volume"] += 1
            continue

        # Attach computed fields
        m["days_to_close"]  = round(days, 2)
        m["hours_to_close"] = round(hours, 2)
        m["close_date"]     = close_dt.strftime("%Y-%m-%d %H:%M UTC")
        passed.append(m)

    print(f"\n[FILTER] {total} markets → {len(passed)} passed filters")
    print(f"         Rejected: {rejected}")
    return passed


# ─────────────────────────────────────────────
#  ANOMALY DETECTION
# ─────────────────────────────────────────────

def detect_anomalies(markets: List[Dict]) -> List[Dict]:
    """
    Flag markets with unusual behaviour:
      - Probability near the extremes (over 90% or under 10%) — potential
        mispricing or insider activity
      - High volume spike relative to liquidity
      - Market closing very soon but still highly uncertain (prob ~50%)
    """
    flagged_count = 0

    for m in markets:
        prob    = m.get("probability", 0.5)
        liq     = m.get("totalLiquidity", 1)
        vol     = m.get("volume", 0)
        days    = m.get("days_to_close", 30)
        reasons = []

        # ── Extreme probability (possible mispricing) ────────
        if prob > 0.90 or prob < 0.10:
            reasons.append(f"extreme_prob={round(prob*100,1)}%")

        # ── Volume-to-liquidity ratio spike ──────────────────
        vol_ratio = vol / max(liq, 1)
        if vol_ratio > 3.0:
            reasons.append(f"vol_spike={round(vol_ratio,1)}x")

        # ── High uncertainty close to expiry ─────────────────
        if days <= 3 and 0.40 <= prob <= 0.60:
            reasons.append(f"uncertain_near_expiry={days}d")

        if reasons:
            m["anomaly_flagged"] = True
            m["anomaly_reasons"] = ", ".join(reasons)
            flagged_count += 1
        else:
            m["anomaly_flagged"] = False
            m["anomaly_reasons"] = ""

    print(f"[ANOMALY] {flagged_count} markets flagged")
    return markets


# ─────────────────────────────────────────────
#  RANKING
# ─────────────────────────────────────────────

def rank_markets(markets: List[Dict]) -> List[Dict]:
    """Sort markets by opportunity score (highest first)."""
    for m in markets:
        m["opportunity_score"] = opportunity_score(m)
    return sorted(markets, key=lambda x: x["opportunity_score"], reverse=True)


# ─────────────────────────────────────────────
#  OUTPUT
# ─────────────────────────────────────────────

def print_report(markets: List[Dict], top_n: int = 10):
    """Print the top N opportunities to the terminal."""
    print(f"\n{'='*70}")
    print(f"  POLYBOT SCANNER REPORT — {now_utc().strftime('%Y-%m-%d %H:%M UTC')}")
    print(f"  Top {min(top_n, len(markets))} opportunities (paper trade mode)")
    print(f"{'='*70}\n")

    for i, m in enumerate(markets[:top_n], 1):
        prob   = m.get("probability", 0)
        flag   = "⚠️ FLAGGED" if m.get("anomaly_flagged") else ""
        print(f"  #{i:02d}  {m.get('question', 'Unknown')[:65]}")
        print(f"       Prob: {round(prob*100,1)}%  |  "
              f"Liq: {round(m.get('totalLiquidity',0))}  |  "
              f"Vol: {round(m.get('volume',0))}  |  "
              f"Closes: {m.get('days_to_close')}d  |  "
              f"Score: {m.get('opportunity_score')}  {flag}")
        if m.get("anomaly_reasons"):
            print(f"       Reason: {m['anomaly_reasons']}")
        print(f"       URL: {m.get('url', '')}")
        print()


def save_to_csv(markets: List[Dict], filepath: str):
    """Append this scan's results to a CSV log file."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)

    fields = [
        "scan_time", "id", "question", "probability", "totalLiquidity",
        "volume", "days_to_close", "close_date", "opportunity_score",
        "anomaly_flagged", "anomaly_reasons", "url",
    ]

    file_exists = os.path.isfile(filepath)
    scan_time   = now_utc().strftime("%Y-%m-%d %H:%M UTC")

    with open(filepath, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if not file_exists:
            writer.writeheader()
        for m in markets:
            m["scan_time"] = scan_time
            writer.writerow(m)

    print(f"[LOG] {len(markets)} markets saved to {filepath}")


def save_summary_json(markets: List[Dict], top_n: int = 20):
    """Save a clean JSON summary of the top opportunities."""
    path = "logs/latest_scan.json"
    os.makedirs("logs", exist_ok=True)

    summary = {
        "scan_time" : now_utc().isoformat(),
        "total_found": len(markets),
        "top_markets": []
    }

    keys = ["id", "question", "probability", "totalLiquidity", "volume",
            "days_to_close", "close_date", "opportunity_score",
            "anomaly_flagged", "anomaly_reasons", "url"]

    for m in markets[:top_n]:
        summary["top_markets"].append({k: m.get(k) for k in keys})

    with open(path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print(f"[LOG] Summary saved to {path}")


# ─────────────────────────────────────────────
#  V2: parametric run_scan + CLI
# ─────────────────────────────────────────────

import argparse
import json as _json

from position_registry import is_held
import do_not_trade


def run_scan(top: int = 10) -> list:
    """Fetch, filter, rank, and return the top N markets (excluding held positions
    and anything currently on the structural do-not-trade list)."""
    raw = fetch_markets(limit=CONFIG["fetch_limit"])
    if not raw:
        return []
    filtered = filter_markets(raw)
    if not filtered:
        return []
    analysed = detect_anomalies(filtered)
    ranked = rank_markets(analysed)

    # Filter out positions we already hold + markets flagged as structurally
    # non-tradeable by a prior run (e.g. postponed fight, ambiguous question).
    # Claude sees these downstream only if the operator manually removes the
    # entry or the `until` date passes.
    blocked_before = len(ranked)
    ranked = [
        m for m in ranked
        if not is_held(m["id"]) and not do_not_trade.is_blocked(m["id"])
    ]
    blocked_count = blocked_before - len(ranked)
    if blocked_count:
        print(f"[SCAN] Filtered {blocked_count} markets via do_not_trade list")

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

    if args.json:
        # Silence side-effect prints from run_scan so stdout is pure JSON
        import contextlib
        import io
        import sys as _sys
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            markets = run_scan(top=args.top)
        keys = ["id", "question", "probability", "totalLiquidity", "volume",
                "days_to_close", "close_date", "opportunity_score",
                "anomaly_flagged", "anomaly_reasons", "url"]
        slim = [{k: m.get(k) for k in keys} for m in markets]
        _sys.stdout.write(_json.dumps(slim, indent=2) + "\n")
    else:
        markets = run_scan(top=args.top)
        print_report(markets, top_n=args.top)


if __name__ == "__main__":
    main()
