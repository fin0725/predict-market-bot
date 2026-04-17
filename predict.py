"""
=============================================================
  PolyBot — Step 3: Prediction Engine
=============================================================
  Takes research briefs from Step 2 and estimates the TRUE
  probability of each market resolving YES.

  Pipeline:
    1. Load research briefs (from research.py output)
    2. Run Bayesian rule-based model on each market
    3. Run OpenRouter AI model (if API key is set)
    4. Combine via weighted ensemble
    5. Generate trade signal if edge > 4% and confidence ok
    6. Log prediction for Brier Score calibration tracking

  Run standalone:  python predict.py
  Or import:       from predict import predict_market
=============================================================
"""

import sys
import os
import json
import textwrap
from datetime import datetime, timezone
from typing import List, Dict, Optional

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))

from bayesian_model  import estimate_probability
from groq_model import ai_estimate
from ensemble        import combine
from calibration     import log_prediction, print_stats


# ─────────────────────────────────────────────
#  MAIN PREDICTION FUNCTION
# ─────────────────────────────────────────────

def predict_market(market: Dict, research_brief: Dict, log: bool = True) -> Dict:
    """
    Run the full prediction pipeline for a single market.

    Returns a prediction dict with p_model, edge, signal, and confidence.
    """
    question = market.get("question", "")
    p_market = market.get("probability", 0.5)

    print(f"\n{'─'*60}")
    print(f"  PREDICTING: {question[:55]}")
    print(f"  Market prob: {round(p_market*100,1)}%")
    print(f"{'─'*60}")

    # ── 1. Bayesian rule-based estimate ──────────────────────
    print("  [MODEL 1] Running Bayesian rule-based model...")
    bayesian = estimate_probability(market, research_brief)
    print(f"            → p_model: {round(bayesian['p_model']*100,1)}%  "
          f"edge: {round(bayesian['edge']*100,1)}%  "
          f"confidence: {bayesian['confidence']}")

    # ── 2. AI estimate (Groq) ────────────────────────────────
    print("  [MODEL 2] Running Groq AI model...")
    ai = ai_estimate(market, research_brief)
    if ai["model_type"] != "fallback":
        print(f"            → p_model: {round(ai['p_model']*100,1)}%  "
              f"confidence: {ai.get('confidence','?')}")
        if ai.get("reasoning"):
            wrapped = textwrap.fill(
                ai["reasoning"],
                width=60,
                initial_indent="            → Reasoning: ",
                subsequent_indent="                         ",
            )
            print(wrapped)

    # ── 3. Ensemble ──────────────────────────────────────────
    print("  [ENSEMBLE] Combining signals...")
    result = combine(bayesian, ai)

    # Attach market context
    result["market_id"] = market.get("id", "unknown")
    result["question"]  = question
    result["predicted_at"] = datetime.now(timezone.utc).isoformat()

    # ── 4. Log for calibration tracking ──────────────────────
    if log:
        log_prediction(
            market_id  = result["market_id"],
            question   = question,
            p_model    = result["p_model"],
            p_market   = p_market,
            edge       = result["edge"],
            side       = result.get("side"),
            confidence = result["confidence"],
        )

    # ── 5. Print result ──────────────────────────────────────
    _print_prediction(result)

    return result


def _print_prediction(result: Dict):
    """Print a clean prediction summary to the terminal."""
    edge_pct  = round(result["edge"] * 100, 1)
    icon      = "✅" if result["should_trade"] else "⏸️"

    print(f"\n  ┌─ PREDICTION RESULT ─────────────────────────────┐")
    print(f"  │ p_model    : {round(result['p_model']*100,1)}%")
    print(f"  │ p_market   : {round(result['p_market']*100,1)}%")
    print(f"  │ Edge       : {edge_pct:+.1f}%")
    print(f"  │ Confidence : {result['confidence']}")
    print(f"  │ Source     : {result['source']}")
    if result["models"].get("ai"):
        agree = "✓ Agree" if result["both_agree"] else "✗ Disagree"
        print(f"  │ Models     : {agree}  (gap: {round(result['disagreement']*100,1)}%)")
    print(f"  ├──────────────────────────────────────────────────┤")
    print(f"  │ {icon}  {result['signal']}")
    print(f"  └──────────────────────────────────────────────────┘")


# ─────────────────────────────────────────────
#  BATCH PREDICTION
# ─────────────────────────────────────────────

def predict_batch(briefs: List[Dict]) -> List[Dict]:
    """
    Run predictions for all research briefs.
    A brief must contain both 'market' context and research data.
    Saves results to logs/predictions.json
    """
    predictions = []

    for brief in briefs:
        # research.py embeds market info in the brief
        market = {
            "id"          : brief.get("market_id"),
            "question"    : brief.get("question"),
            "probability" : brief.get("market_prob", 0.5),
            "anomaly_flagged": False,
        }
        prediction = predict_market(market, brief, log=True)
        predictions.append(prediction)

    # Save all predictions
    os.makedirs("logs", exist_ok=True)
    path = "logs/predictions.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(predictions, f, indent=2, default=str)
    print(f"\n[LOG] {len(predictions)} predictions saved to {path}")

    # Show calibration stats
    print_stats()

    return predictions


# ─────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────

if __name__ == "__main__":
    briefs_path = "logs/research_briefs.json"

    if os.path.exists(briefs_path):
        with open(briefs_path, "r") as f:
            briefs = json.load(f)
        print(f"\n[PREDICT] Loaded {len(briefs)} research briefs")
        predict_batch(briefs)
    else:
        # Standalone test with mock data
        print("\n[PREDICT] No research briefs found — running with mock data\n")

        mock_market = {
            "id"             : "mock_001",
            "question"       : "Will the Fed cut interest rates before June 2026?",
            "probability"    : 0.49,
            "anomaly_flagged": False,
        }
        mock_brief = {
            "market_id"    : "mock_001",
            "question"     : "Will the Fed cut interest rates before June 2026?",
            "market_prob"  : 0.49,
            "sources_found": 7,
            "sentiment"    : {
                "label"   : "BULLISH",
                "compound": 0.28,
                "strength": 0.57,
                "consensus": "Moderate bullish lean (57% of sources)",
                "bullish" : 4,
                "bearish" : 1,
                "neutral" : 2,
            },
            "comparison": {
                "narrative_prob": 0.612,
                "market_prob"   : 0.49,
                "gap"           : 0.122,
                "alignment"     : "NARRATIVE ABOVE MARKET by 12.2% → potential YES edge",
            },
            "top_headlines": [
                {"source": "Reuters", "title": "Fed signals possible rate cut in May",
                 "sentiment": "BULLISH", "compound": 0.45, "url": ""},
                {"source": "Reddit r/economics", "title": "Rate cut before summer is priced in",
                 "sentiment": "BULLISH", "compound": 0.38, "url": ""},
                {"source": "BBC", "title": "Fed officials divided on rate path",
                 "sentiment": "NEUTRAL", "compound": -0.05, "url": ""},
            ],
        }

        predict_market(mock_market, mock_brief, log=True)
        print_stats()
