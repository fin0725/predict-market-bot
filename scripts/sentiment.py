"""
Sentiment Analyser — VADER
───────────────────────────
Uses VADER (Valence Aware Dictionary and sEntiment Reasoner),
a free rule-based model tuned for social media and news text.

No API key. No cost. Works offline.

VADER returns a compound score from -1.0 (very negative)
to +1.0 (very positive). We map this to trading signals:

  compound >= +0.20  → BULLISH  (supports YES)
  compound <= -0.20  → BEARISH  (supports NO)
  between            → NEUTRAL

When you later add an AI API key, swap out analyse_text()
with an LLM call for much richer reasoning.
"""

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
from typing import List, Dict, Tuple

_analyser = SentimentIntensityAnalyzer()

# Thresholds
BULLISH_THRESHOLD =  0.20
BEARISH_THRESHOLD = -0.20


def analyse_text(text: str) -> Dict:
    """
    Analyse a single piece of text and return sentiment scores.
    """
    scores  = _analyser.polarity_scores(text)
    compound = scores["compound"]

    if compound >= BULLISH_THRESHOLD:
        label = "BULLISH"
    elif compound <= BEARISH_THRESHOLD:
        label = "BEARISH"
    else:
        label = "NEUTRAL"

    return {
        "compound": round(compound, 4),
        "positive": round(scores["pos"], 3),
        "negative": round(scores["neg"], 3),
        "neutral" : round(scores["neu"], 3),
        "label"   : label,
    }


def analyse_articles(articles: List[Dict]) -> List[Dict]:
    """
    Run sentiment analysis on a list of articles.
    Adds 'sentiment' key to each article dict.
    """
    for article in articles:
        text = article.get("text") or article.get("title", "")
        article["sentiment"] = analyse_text(text)
    return articles


def aggregate_sentiment(articles: List[Dict]) -> Dict:
    """
    Aggregate individual article sentiments into an overall signal.

    Weighting logic:
      - Articles with higher 'score' (Reddit upvotes) count more
      - All news articles count equally (weight = 1)

    Returns a summary dict with overall label, average compound,
    counts per label, and consensus strength (0–1).
    """
    if not articles:
        return {
            "label"     : "NEUTRAL",
            "compound"  : 0.0,
            "bullish"   : 0,
            "bearish"   : 0,
            "neutral"   : 0,
            "total"     : 0,
            "strength"  : 0.0,
            "consensus" : "No data",
        }

    total_weight  = 0.0
    weighted_sum  = 0.0
    counts = {"BULLISH": 0, "BEARISH": 0, "NEUTRAL": 0}

    for a in articles:
        s      = a.get("sentiment", {})
        weight = max(1, a.get("score", 1))   # Reddit score or 1 for news
        compound = s.get("compound", 0.0)
        label    = s.get("label", "NEUTRAL")

        weighted_sum  += compound * weight
        total_weight  += weight
        counts[label] += 1

    avg_compound = weighted_sum / max(total_weight, 1)
    total        = len(articles)

    # Determine overall label
    if avg_compound >= BULLISH_THRESHOLD:
        label = "BULLISH"
    elif avg_compound <= BEARISH_THRESHOLD:
        label = "BEARISH"
    else:
        label = "NEUTRAL"

    # Consensus strength: how one-sided is the sentiment?
    dominant = max(counts.values())
    strength = round(dominant / max(total, 1), 2)

    # Human-readable consensus description
    if strength >= 0.70:
        consensus = f"Strong {label.lower()} consensus ({int(strength*100)}% of sources)"
    elif strength >= 0.50:
        consensus = f"Moderate {label.lower()} lean ({int(strength*100)}% of sources)"
    else:
        consensus = f"Mixed signals — no clear consensus"

    return {
        "label"    : label,
        "compound" : round(avg_compound, 4),
        "bullish"  : counts["BULLISH"],
        "bearish"  : counts["BEARISH"],
        "neutral"  : counts["NEUTRAL"],
        "total"    : total,
        "strength" : strength,
        "consensus": consensus,
    }


def narrative_vs_market(sentiment: Dict, p_market: float) -> Dict:
    """
    Compare the sentiment narrative against what the market is pricing.
    This is where you identify the gap — potential edge.

    p_market: current market probability (0–1)
    """
    label    = sentiment["label"]
    compound = sentiment["compound"]

    # Implied narrative probability (rough conversion from compound score)
    # compound ranges -1 to +1, we map to 0.1–0.9 probability range
    narrative_prob = round(0.5 + (compound * 0.4), 3)
    narrative_prob = max(0.05, min(0.95, narrative_prob))

    gap = round(narrative_prob - p_market, 3)

    if abs(gap) < 0.05:
        alignment = "ALIGNED — narrative matches market price"
    elif gap > 0:
        alignment = f"NARRATIVE ABOVE MARKET by {round(gap*100,1)}% — potential YES edge"
    else:
        alignment = f"NARRATIVE BELOW MARKET by {round(abs(gap)*100,1)}% — potential NO edge"

    return {
        "narrative_prob": narrative_prob,
        "market_prob"   : p_market,
        "gap"           : gap,
        "alignment"     : alignment,
    }
