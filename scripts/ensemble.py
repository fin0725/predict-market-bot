"""
Ensemble Combiner
──────────────────
Combines signals from multiple models into a single probability estimate.

Current models:
  1. Bayesian rule-based  (weight: 0.55 when AI unavailable, else 0.40)
  2. OpenRouter AI         (weight: 0.60 when available)

When AI is unavailable (no key or all fail), the rule-based model
carries full weight. As you add more models, add them here.

Design inspired by the guide's recommendation:
  "Some of the most successful bots use 3-5 AI models with different roles.
   Each votes independently and consensus drives the decision."
"""

from typing import Dict, List


# ── Model weights when both are available ─────────────────────
WEIGHTS_FULL = {
    "bayesian_rule_based": 0.40,
    "openrouter"         : 0.60,
}

# ── Model weights when AI is unavailable ─────────────────────
WEIGHTS_RULE_ONLY = {
    "bayesian_rule_based": 1.00,
}

MIN_EDGE_TO_SIGNAL = 0.04   # Must have >4% edge to generate a trade signal


def combine(bayesian: Dict, ai: Dict) -> Dict:
    """
    Weighted average of model estimates.

    If the AI returned a fallback (no key), rely 100% on the rule-based model.
    If both are available, weight them and check for consensus.
    """
    ai_is_live = ai.get("model_type", "fallback") != "fallback"

    if ai_is_live:
        w_bayes = WEIGHTS_FULL["bayesian_rule_based"]
        w_ai    = WEIGHTS_FULL["openrouter"]
        p_model = round(
            bayesian["p_model"] * w_bayes +
            ai["p_model"]       * w_ai,
            4
        )
        source  = f"Ensemble (Bayesian {int(w_bayes*100)}% + AI {int(w_ai*100)}%)"
    else:
        p_model = bayesian["p_model"]
        source  = "Bayesian rule-based only (AI unavailable)"

    p_market = bayesian["p_market"]
    edge     = round(p_model - p_market, 4)

    # ── Consensus check ───────────────────────────────────────
    # If both models agree on direction, confidence is higher
    if ai_is_live:
        both_agree = (
            (bayesian["p_model"] > p_market and ai["p_model"] > p_market) or
            (bayesian["p_model"] < p_market and ai["p_model"] < p_market)
        )
        disagreement = abs(bayesian["p_model"] - ai["p_model"])
    else:
        both_agree    = True
        disagreement  = 0.0

    # ── Confidence ────────────────────────────────────────────
    bayes_conf = bayesian.get("confidence", "LOW")
    ai_conf    = ai.get("confidence", "LOW") if ai_is_live else "LOW"
    conf_score = {"HIGH": 2, "MEDIUM": 1, "LOW": 0}

    avg_conf = (conf_score[bayes_conf] + conf_score[ai_conf]) / (2 if ai_is_live else 1)
    if avg_conf >= 1.5 and both_agree and disagreement < 0.10:
        confidence = "HIGH"
    elif avg_conf >= 0.8:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"

    # ── Trade signal ──────────────────────────────────────────
    if abs(edge) >= MIN_EDGE_TO_SIGNAL and confidence != "LOW":
        side   = "YES" if edge > 0 else "NO"
        signal = f"TRADE SIGNAL: BUY {side} — edge {round(edge*100,1)}% ({confidence} confidence)"
        should_trade = True
    else:
        if abs(edge) < MIN_EDGE_TO_SIGNAL:
            signal = f"NO SIGNAL — edge {round(edge*100,1)}% below minimum {int(MIN_EDGE_TO_SIGNAL*100)}%"
        else:
            signal = f"NO SIGNAL — confidence too low ({confidence})"
        should_trade = False

    return {
        "p_model"      : p_model,
        "p_market"     : p_market,
        "edge"         : edge,
        "side"         : ("YES" if edge > 0 else "NO") if should_trade else None,
        "confidence"   : confidence,
        "should_trade" : should_trade,
        "signal"       : signal,
        "source"       : source,
        "both_agree"   : both_agree,
        "disagreement" : round(disagreement, 4),
        "models"       : {
            "bayesian": {
                "p_model"   : bayesian["p_model"],
                "confidence": bayesian.get("confidence", "?"),
            },
            "ai": {
                "p_model"   : ai["p_model"],
                "confidence": ai.get("confidence", "?"),
                "model"     : ai.get("model_type", "fallback"),
            } if ai_is_live else None,
        },
    }
