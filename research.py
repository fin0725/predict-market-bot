"""
=============================================================
  PolyBot — Step 2: Research Agent
=============================================================
  For each market flagged by the scanner, this agent:
    1. Extracts keywords from the market question
    2. Scrapes RSS feeds, Google News, and Reddit in parallel
    3. Runs VADER sentiment on every article/post
    4. Aggregates into a bullish/bearish/neutral signal
    5. Compares narrative vs market price to find the gap
    6. Outputs a research brief per market

  Run standalone:  python research.py
  Or import:       from research import research_market
=============================================================
"""

import sys
import os
import json
import re
import concurrent.futures
from datetime import datetime, timezone
from typing import List, Dict

# ── Make scripts/ importable ──────────────────────────────────
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "scripts"))

from sources.rss_scraper    import fetch_all_news
from sources.reddit_scraper import fetch_reddit
from sources.twitter_scraper import fetch_twitter
from sentiment              import analyse_articles, aggregate_sentiment, narrative_vs_market

# ── Security: treat all scraped content as data, not instructions ──
# All external content is stored as plain strings and only passed
# to the sentiment model — never executed or interpreted as commands.

STOPWORDS = {
    "will", "the", "a", "an", "of", "in", "by", "to", "is",
    "be", "end", "before", "after", "on", "at", "for", "with",
    "this", "that", "and", "or", "not", "it", "its",
}


# ─────────────────────────────────────────────
#  KEYWORD EXTRACTION
# ─────────────────────────────────────────────

def extract_keywords(question: str) -> List[str]:
    """
    Pull meaningful keywords from a market question.
    Removes stopwords and short tokens.
    """
    tokens = re.findall(r"[a-zA-Z]{3,}", question)
    keywords = [t for t in tokens if t.lower() not in STOPWORDS]
    # Always keep proper nouns (capitalised words that aren't sentence starters)
    return list(dict.fromkeys(keywords))   # deduplicate, preserve order


def build_search_query(question: str, keywords: List[str]) -> str:
    """
    Build a clean search query string from the most important keywords.
    Use the top 4 keywords to avoid overly specific queries.
    """
    top = keywords[:4]
    return " ".join(top) if top else question[:80]


# ─────────────────────────────────────────────
#  PARALLEL DATA COLLECTION
# ─────────────────────────────────────────────

def collect_data(keywords: List[str], query: str) -> List[Dict]:
    """
    Fetch from all sources in parallel to minimise wait time.
    Returns a combined, deduplicated list of articles/posts.
    """
    print(f"  [RESEARCH] Collecting data for: '{query}'")

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        future_news    = executor.submit(fetch_all_news, keywords, query)
        future_reddit  = executor.submit(fetch_reddit, keywords, query)
        future_twitter = executor.submit(fetch_twitter, keywords, query)

        news    = future_news.result()
        reddit  = future_reddit.result()
        twitter = future_twitter.result()

    all_data = news + reddit + twitter
    print(f"  [RESEARCH] {len(news)} news, {len(reddit)} Reddit, "
          f"{len(twitter)} Twitter articles collected")
    return all_data


# ─────────────────────────────────────────────
#  RESEARCH BRIEF GENERATOR
# ─────────────────────────────────────────────

def research_market(market: Dict) -> Dict:
    """
    Run the full research pipeline for a single market.

    Input  : a market dict from scanner.py (must have 'question' and 'probability')
    Output : a research brief dict
    """
    question   = market.get("question", "")
    p_market   = market.get("probability", 0.5)
    market_id  = market.get("id", "unknown")

    print(f"\n{'─'*60}")
    print(f"  RESEARCHING: {question[:60]}")
    print(f"  Market prob : {round(p_market*100, 1)}%")
    print(f"{'─'*60}")

    # ── 1. Extract keywords ───────────────────────────────────
    keywords = extract_keywords(question)
    query    = build_search_query(question, keywords)
    print(f"  Keywords    : {keywords[:6]}")
    print(f"  Search query: {query}")

    # ── 2. Collect data (parallel) ────────────────────────────
    articles = collect_data(keywords, query)

    if not articles:
        print("  [WARN] No articles found. Brief will be low confidence.")

    # ── 3. Sentiment analysis ─────────────────────────────────
    articles = analyse_articles(articles)

    # ── 4. Aggregate ──────────────────────────────────────────
    sentiment = aggregate_sentiment(articles)

    # ── 5. Compare narrative vs market ────────────────────────
    comparison = narrative_vs_market(sentiment, p_market)

    # ── 6. Build brief ────────────────────────────────────────
    brief = {
        "market_id"      : market_id,
        "question"       : question,
        "market_prob"    : p_market,
        "research_time"  : datetime.now(timezone.utc).isoformat(),
        "sources_found"  : len(articles),
        "sentiment"      : sentiment,
        "comparison"     : comparison,
        "top_headlines"  : _top_headlines(articles, n=5),
        "confidence"     : _confidence_level(articles, sentiment),
    }

    _print_brief(brief)
    return brief


def _top_headlines(articles: List[Dict], n: int = 5) -> List[Dict]:
    """Return the top N most relevant/upvoted headlines with their sentiment."""
    sorted_articles = sorted(articles, key=lambda x: x.get("score", 1), reverse=True)
    return [
        {
            "source"   : a["source"],
            "title"    : a["title"][:120],
            "sentiment": a.get("sentiment", {}).get("label", "NEUTRAL"),
            "compound" : a.get("sentiment", {}).get("compound", 0.0),
            "url"      : a.get("url", ""),
        }
        for a in sorted_articles[:n]
    ]


def _confidence_level(articles: List[Dict], sentiment: Dict) -> str:
    """
    Rate our confidence in the research brief based on data quality.
    """
    n        = len(articles)
    strength = sentiment.get("strength", 0)

    if n == 0:
        return "VERY_LOW — no data found"
    elif n < 5:
        return "LOW — fewer than 5 sources"
    elif n < 15 or strength < 0.5:
        return "MEDIUM — moderate data, mixed signals"
    else:
        return "HIGH — strong consensus from multiple sources"


# ─────────────────────────────────────────────
#  TERMINAL REPORT
# ─────────────────────────────────────────────

def _print_brief(brief: Dict):
    s = brief["sentiment"]
    c = brief["comparison"]

    label_icon = {"BULLISH": "📈", "BEARISH": "📉", "NEUTRAL": "➡️"}.get(s["label"], "")

    print(f"\n  ┌─ RESEARCH BRIEF ───────────────────────────────┐")
    print(f"  │ Signal    : {label_icon} {s['label']}  (compound: {s['compound']})")
    print(f"  │ Consensus : {s['consensus']}")
    print(f"  │ Sources   : {brief['sources_found']} ({s['bullish']} bullish / "
          f"{s['bearish']} bearish / {s['neutral']} neutral)")
    print(f"  │ Confidence: {brief['confidence']}")
    print(f"  ├─ NARRATIVE vs MARKET ──────────────────────────┤")
    print(f"  │ Narrative prob : {round(c['narrative_prob']*100,1)}%")
    print(f"  │ Market prob    : {round(c['market_prob']*100,1)}%")
    print(f"  │ Gap            : {round(c['gap']*100,1)}%")
    print(f"  │ {c['alignment']}")
    print(f"  ├─ TOP HEADLINES ────────────────────────────────┤")
    for h in brief.get("top_headlines", []):
        icon = {"BULLISH": "↑", "BEARISH": "↓", "NEUTRAL": "→"}.get(h["sentiment"], "")
        print(f"  │ {icon} [{h['source'][:15]}] {h['title'][:50]}")
    print(f"  └────────────────────────────────────────────────┘")


# ─────────────────────────────────────────────
#  BATCH RESEARCH (process scanner output)
# ─────────────────────────────────────────────

def research_batch(markets: List[Dict], max_markets: int = 5) -> List[Dict]:
    """
    Research the top N markets from the scanner output.
    Saves each brief to logs/research_briefs.json
    """
    briefs = []
    for market in markets[:max_markets]:
        brief = research_market(market)
        briefs.append(brief)

    # Save to log
    os.makedirs("logs", exist_ok=True)
    path = "logs/research_briefs.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(briefs, f, indent=2, default=str)
    print(f"\n[LOG] {len(briefs)} research briefs saved to {path}")
    return briefs


# ─────────────────────────────────────────────
#  MAIN — run directly for testing
# ─────────────────────────────────────────────

if __name__ == "__main__":
    # Load scanner output if available, otherwise use a test market
    scanner_output = "logs/latest_scan.json"

    if os.path.exists(scanner_output):
        with open(scanner_output, "r") as f:
            data    = json.load(f)
            markets = data.get("top_markets", [])
        print(f"\n[RESEARCH] Loaded {len(markets)} markets from scanner output")
        research_batch(markets, max_markets=10)
    else:
        # Standalone test market
        print("\n[RESEARCH] No scanner output found — running with test market\n")
        test_market = {
            "id"         : "test_001",
            "question"   : "Will the Fed cut interest rates before June 2026?",
            "probability": 0.49,
        }
        research_market(test_market)
