"""
Rule-Based Bayesian Probability Estimator
──────────────────────────────────────────
Estimates the true probability of a market resolving YES by
combining multiple signals using Bayesian updating.

No API key needed. Works offline.

How it works:
  1. Start with the market price as the prior (the crowd's best guess)
  2. Update the prior based on each signal:
       - Sentiment score from research
       - Volume anomaly (unusual activity = new information)
       - Source consensus strength
       - Time decay (less certain closer to close)
  3. Return a posterior probability estimate with confidence level
"""

import math
from typing import Dict, List


# ─────────────────────────────────────────────
#  SIGNAL WEIGHTS
#  Tune these as you collect real performance data
# ─────────────────────────────────────────────
WEIGHTS = {
    "sentiment_compound"  : 0.35,   # VADER compound sentiment (-1 to +1)
    "source_consensus"    : 0.25,   # How one-sided the sources are (0–1)
    "volume_anomaly"      : 0.20,   # Unusual volume spike flag
    "narrative_gap"       : 0.20,   # Gap between narrative and market price
}


def _logit(p: float) -> float:
    """Convert probability to log-odds (logit space for Bayesian updating)."""
    p = max(0.01, min(0.99, p))
    return math.log(p / (1 - p))


def _sigmoid(logit: float) -> float:
    """Convert log-odds back to probability."""
    return 1 / (1 + math.exp(-logit))


def _sentiment_signal(research_brief: Dict) -> float:
    """
    Convert sentiment compound score to a probability adjustment.
    compound: +1.0 → strong bullish push toward 1.0
    compound: -1.0 → strong bearish push toward 0.0
    """
    s = research_brief.get("sentiment", {})
    compound = s.get("compound", 0.0)
    # Scale: compound of +0.5 gives ~+0.2 logit push
    return compound * 0.4


def _consensus_signal(research_brief: Dict) -> float:
    """
    Stronger source consensus = larger adjustment away from 0.5.
    Weak consensus = stay near the market price.
    """
    s = research_brief.get("sentiment", {})
    compound  = s.get("compound", 0.0)
    strength  = s.get("strength", 0.0)   # 0–1 how one-sided sources are
    # Only push if consensus is meaningful (> 0.5 strength)
    if strength < 0.5:
        return 0.0
    return compound * strength * 0.3


def _volume_signal(market: Dict) -> float:
    """
    A volume spike (anomaly_flagged) means new information entered the market.
    Direction of the signal depends on how extreme the current probability is.
    If probability is extreme (< 0.15 or > 0.85), the spike confirms direction.
    If probability is near 0.5, the spike introduces uncertainty.
    """
    if not market.get("anomaly_flagged"):
        return 0.0

    p = market.get("probability", 0.5)
    reasons = market.get("anomaly_reasons", "")

    if "vol_spike" not in reasons:
        return 0.0

    # Spike at extreme probability → confirms the move (small reinforcement)
    if p > 0.80:
        return +0.15
    elif p < 0.20:
        return -0.15
    # Spike near 0.5 → mild uncertainty adjustment toward market
    return 0.0


def _narrative_gap_signal(research_brief: Dict) -> float:
    """
    Direct use of the narrative vs market gap from Step 2.
    Gap > 0 → narrative is above market → push probability up
    Gap < 0 → narrative is below market → push probability down
    """
    c = research_brief.get("comparison", {})
    gap = c.get("gap", 0.0)
    # Scale: a 10% gap gives ~0.1 logit push
    return gap * 1.0


def estimate_probability(market: Dict, research_brief: Dict) -> Dict:
    """
    Main function. Combines all signals via Bayesian updating in logit space.

    Returns a dict with:
      - p_model      : final estimated probability
      - p_market     : original market probability
      - edge         : p_model - p_market
      - confidence   : LOW / MEDIUM / HIGH
      - signals      : breakdown of each signal's contribution
      - explanation  : human-readable summary
    """
    p_market = market.get("probability", 0.5)
    prior    = _logit(p_market)

    # ── Compute each signal ──────────────────────────────────
    sig_sentiment  = _sentiment_signal(research_brief)
    sig_consensus  = _consensus_signal(research_brief)
    sig_volume     = _volume_signal(market)
    sig_gap        = _narrative_gap_signal(research_brief)

    # ── Weighted sum of adjustments ──────────────────────────
    total_adjustment = (
        sig_sentiment * WEIGHTS["sentiment_compound"] +
        sig_consensus * WEIGHTS["source_consensus"]   +
        sig_volume    * WEIGHTS["volume_anomaly"]      +
        sig_gap       * WEIGHTS["narrative_gap"]
    )

    # ── Update prior ─────────────────────────────────────────
    posterior_logit = prior + total_adjustment
    p_model         = round(_sigmoid(posterior_logit), 4)
    edge            = round(p_model - p_market, 4)

    # ── Confidence based on data quality ─────────────────────
    sources = research_brief.get("sources_found", 0)
    strength = research_brief.get("sentiment", {}).get("strength", 0)

    if sources >= 10 and strength >= 0.6:
        confidence = "HIGH"
    elif sources >= 5 or strength >= 0.4:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"

    # ── Explanation ───────────────────────────────────────────
    direction = "YES" if edge > 0 else "NO"
    explanation = (
        f"Rule-based model estimates {round(p_model*100,1)}% "
        f"(market: {round(p_market*100,1)}%). "
        f"Edge: {round(edge*100,1)}% toward {direction}. "
        f"Confidence: {confidence}."
    )

    return {
        "p_model"   : p_model,
        "p_market"  : p_market,
        "edge"      : edge,
        "confidence": confidence,
        "signals"   : {
            "sentiment_adjustment" : round(sig_sentiment, 4),
            "consensus_adjustment" : round(sig_consensus, 4),
            "volume_adjustment"    : round(sig_volume, 4),
            "gap_adjustment"       : round(sig_gap, 4),
            "total_adjustment"     : round(total_adjustment, 4),
        },
        "explanation": explanation,
        "model_type" : "bayesian_rule_based",
    }
