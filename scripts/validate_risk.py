"""
=============================================================
  PolyBot — Risk Validator (Step 4 prep)
=============================================================
  Deterministic risk checks and Kelly Criterion sizing.
  All rules are enforced in code — not in language instructions
  — so they behave consistently every single time.

  Usage: import validate_risk and call check_trade() before
         any paper or live bet is placed.
=============================================================
"""

from dataclasses import dataclass, field
from typing import List, Tuple

# ─────────────────────────────────────────────
#  BANKROLL CONFIG — Update these before live trading
# ─────────────────────────────────────────────
BANKROLL = {
    "total"             : 10_000,   # Total paper bankroll (Mana or $)
    "max_position_pct"  : 0.05,     # Max 5% of bankroll per trade
    # ── PAPER_TESTING: original real-money design is 15 ──
    # REVERT TO 15 BEFORE REAL-MONEY MIGRATION.
    # Raised 15 → 20 on 2026-04-24 for wider paper-testing diversification,
    # paired with the max_exposure_pct bump below.
    "max_concurrent"    : 20,       # Max open positions at once
    "max_daily_loss_pct": 0.15,     # Stop trading if daily loss > 15%
    "max_drawdown_pct"  : 0.08,     # Block all trades if drawdown > 8%
    "kelly_fraction"    : 0.25,     # Use quarter-Kelly (conservative)
    "min_edge"          : 0.04,     # Minimum edge to consider trading (4%)
    # ── PAPER_TESTING: original real-money design is 0.50 ──
    # REVERT TO 0.50 BEFORE REAL-MONEY MIGRATION.
    # Bump history (all revert together):
    #   0.50 → 0.75 on 2026-04-19: fill 15 slots (15 * 5% = 75%).
    #   0.75 → 1.00 on 2026-04-24: fill 20 slots (20 * 5% = 100%),
    #     paired with max_concurrent 15 → 20 above.
    # Per-position cap (max_position_pct=0.05) and drawdown cap (0.08) are
    # UNCHANGED — those are the real-money-safety rules we never relax.
    "max_exposure_pct"  : 1.00,
}


# ─────────────────────────────────────────────
#  DATA CLASSES
# ─────────────────────────────────────────────

@dataclass
class TradeProposal:
    """A proposed trade to be validated before execution."""
    market_id       : str
    question        : str
    p_model         : float    # Your estimated probability (0–1)
    p_market        : float    # Current market probability (0–1)
    side            : str      # "YES" or "NO"
    bankroll        : float    # Current total bankroll
    open_positions  : int      # Number of currently open positions
    daily_loss      : float    # Today's losses so far (positive number)
    current_exposure: float    # Total current exposure in bankroll units
    peak_bankroll   : float    # Highest bankroll ever reached (for drawdown)


@dataclass
class RiskResult:
    """Result of running risk checks on a TradeProposal."""
    passed          : bool
    position_size   : float = 0.0
    edge            : float = 0.0
    expected_value  : float = 0.0
    kelly_size      : float = 0.0
    failures        : List[str] = field(default_factory=list)
    warnings        : List[str] = field(default_factory=list)


# ─────────────────────────────────────────────
#  KELLY CRITERION
# ─────────────────────────────────────────────

def kelly_fraction(p: float, b: float) -> float:
    """
    Full Kelly formula: f* = (p*b - q) / b
      p = win probability
      q = 1 - p (loss probability)
      b = net odds (decimal odds - 1)

    For binary prediction markets where you pay `price` for a $1 contract:
      b = (1 / p_market) - 1
    """
    q = 1 - p
    if b <= 0:
        return 0.0
    f = (p * b - q) / b
    return max(f, 0.0)   # Never negative


def position_size(p_model: float, p_market: float, bankroll: float) -> Tuple[float, float]:
    """
    Calculate the recommended position size using fractional Kelly.

    Returns (kelly_full, recommended_size) both in bankroll units.
    """
    b         = (1 / p_market) - 1      # Net odds
    f_full    = kelly_fraction(p_model, b)
    f_frac    = f_full * BANKROLL["kelly_fraction"]   # Quarter-Kelly
    max_size  = bankroll * BANKROLL["max_position_pct"]
    rec_size  = min(f_frac * bankroll, max_size)
    # Floor to 2 dp so rounded rec_size never exceeds max_size.
    rec_size  = min(round(rec_size, 2), round(max_size, 2))
    return round(f_full * bankroll, 2), rec_size


# ─────────────────────────────────────────────
#  RISK CHECKS
# ─────────────────────────────────────────────

def check_trade(proposal: TradeProposal) -> RiskResult:
    """
    Run all risk checks on a proposed trade.
    ALL checks must pass before execution is allowed.

    Returns a RiskResult with pass/fail status and recommended size.
    """
    result   = RiskResult(passed=False)
    failures = []
    warnings = []

    p  = proposal.p_model
    pm = proposal.p_market
    br = proposal.bankroll

    # ── 1. EDGE CHECK ────────────────────────────────────────
    #    Your model must believe the edge is > 4%
    edge = p - pm
    result.edge = round(edge, 4)
    if abs(edge) < BANKROLL["min_edge"]:
        failures.append(
            f"EDGE_FAIL: edge={round(edge*100,1)}% < min {BANKROLL['min_edge']*100}%"
        )

    # ── 2. DIRECTION VALIDATION ──────────────────────────────
    #    If buying YES, model probability must be higher than market
    #    If buying NO, model probability must be lower than market
    if proposal.side == "YES" and edge <= 0:
        failures.append("DIRECTION_FAIL: Buying YES but model agrees with or is below market")
    if proposal.side == "NO" and edge >= 0:
        failures.append("DIRECTION_FAIL: Buying NO but model agrees with or is above market")

    # ── 3. POSITION SIZE ─────────────────────────────────────
    # For NO bets use NO-side probabilities for Kelly sizing.
    p_size  = p  if proposal.side == "YES" else (1 - p)
    pm_size = pm if proposal.side == "YES" else (1 - pm)
    kelly_full, rec_size = position_size(p_size, pm_size, br)
    result.kelly_size    = kelly_full
    result.position_size = rec_size

    max_allowed = round(br * BANKROLL["max_position_pct"], 2)
    if rec_size > max_allowed:
        failures.append(
            f"SIZE_FAIL: Recommended size {rec_size} > max allowed {max_allowed}"
        )

    # ── 4. EXPOSURE CHECK ────────────────────────────────────
    #    New position must not push total exposure over the cap.
    max_exposure_pct = BANKROLL["max_exposure_pct"]
    max_total_exposure = br * max_exposure_pct
    new_exposure = proposal.current_exposure + rec_size
    if new_exposure > max_total_exposure:
        failures.append(
            f"EXPOSURE_FAIL: Total exposure {round(new_exposure,2)} would exceed "
            f"{int(max_exposure_pct*100)}% bankroll cap ({round(max_total_exposure,2)})"
        )
    elif new_exposure > max_total_exposure * 0.85:
        warnings.append(f"EXPOSURE_WARN: Approaching max exposure ({round(new_exposure/max_total_exposure*100,1)}%)")

    # ── 5. CONCURRENT POSITIONS CHECK ────────────────────────
    if proposal.open_positions >= BANKROLL["max_concurrent"]:
        failures.append(
            f"POSITIONS_FAIL: {proposal.open_positions} open positions >= max {BANKROLL['max_concurrent']}"
        )

    # ── 6. DAILY LOSS LIMIT ──────────────────────────────────
    daily_loss_pct = proposal.daily_loss / max(br, 1)
    if daily_loss_pct >= BANKROLL["max_daily_loss_pct"]:
        failures.append(
            f"DAILY_LOSS_FAIL: Daily loss {round(daily_loss_pct*100,1)}% >= "
            f"limit {BANKROLL['max_daily_loss_pct']*100}%. Stop trading today."
        )

    # ── 7. DRAWDOWN CHECK ────────────────────────────────────
    drawdown = (proposal.peak_bankroll - br) / max(proposal.peak_bankroll, 1)
    if drawdown >= BANKROLL["max_drawdown_pct"]:
        failures.append(
            f"DRAWDOWN_FAIL: Drawdown {round(drawdown*100,1)}% >= "
            f"max {BANKROLL['max_drawdown_pct']*100}%. All new trades blocked."
        )
    elif drawdown >= BANKROLL["max_drawdown_pct"] * 0.75:
        warnings.append(f"DRAWDOWN_WARN: Drawdown at {round(drawdown*100,1)}% — approaching limit")

    # ── 8. EXPECTED VALUE ────────────────────────────────────
    # For NO bets flip to NO-side probabilities so EV reflects the actual wager.
    p_ev  = p  if proposal.side == "YES" else (1 - p)
    pm_ev = pm if proposal.side == "YES" else (1 - pm)
    b  = (1 / pm_ev) - 1
    ev = p_ev * b - (1 - p_ev)
    result.expected_value = round(ev, 4)
    if ev <= 0:
        failures.append(f"EV_FAIL: Expected value is negative ({round(ev,4)})")

    # ── Final verdict ─────────────────────────────────────────
    result.failures = failures
    result.warnings = warnings
    result.passed   = len(failures) == 0

    return result


# ─────────────────────────────────────────────
#  REPORTER
# ─────────────────────────────────────────────

def print_risk_report(proposal: TradeProposal, result: RiskResult):
    """Print a human-readable risk assessment to the terminal."""
    status = "✅ APPROVED" if result.passed else "❌ BLOCKED"
    print(f"\n{'─'*60}")
    print(f"  RISK CHECK — {status}")
    print(f"  Market : {proposal.question[:55]}")
    print(f"  Side   : {proposal.side}")
    print(f"  p_model: {round(proposal.p_model*100,1)}%   p_market: {round(proposal.p_market*100,1)}%")
    print(f"  Edge   : {round(result.edge*100,1)}%")
    print(f"  EV     : {result.expected_value}")
    print(f"  Kelly (full): {result.kelly_size}   Recommended: {result.position_size}")
    print(f"{'─'*60}")

    if result.failures:
        print("  FAILURES:")
        for f in result.failures:
            print(f"    ✗ {f}")

    if result.warnings:
        print("  WARNINGS:")
        for w in result.warnings:
            print(f"    ⚠ {w}")

    if result.passed:
        print(f"\n  → Place bet of {result.position_size} on {proposal.side}")
    print(f"{'─'*60}\n")


# ─────────────────────────────────────────────
#  DEMO — Run this file directly to see a test
# ─────────────────────────────────────────────

if __name__ == "__main__":
    # Example: model says 65% probability, market says 49% → potential edge
    test_trade = TradeProposal(
        market_id        = "abc123",
        question         = "Will the Fed cut rates before July 2026?",
        p_model          = 0.65,    # Our model estimates 65%
        p_market         = 0.49,    # Market prices at 49%
        side             = "YES",
        bankroll         = 10_000,
        open_positions   = 3,
        daily_loss       = 150,
        current_exposure = 1_200,
        peak_bankroll    = 10_500,
    )

    result = check_trade(test_trade)
    print_risk_report(test_trade, result)

    # Example: bad trade — insufficient edge
    bad_trade = TradeProposal(
        market_id        = "xyz999",
        question         = "Will Bitcoin exceed $100k by end of April?",
        p_model          = 0.52,    # Model says 52%
        p_market         = 0.50,    # Market says 50% — only 2% edge
        side             = "YES",
        bankroll         = 10_000,
        open_positions   = 3,
        daily_loss       = 0,
        current_exposure = 500,
        peak_bankroll    = 10_000,
    )

    bad_result = check_trade(bad_trade)
    print_risk_report(bad_trade, bad_result)
