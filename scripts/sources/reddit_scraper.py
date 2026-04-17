"""
Reddit Scraper
──────────────
Fetches relevant posts from Reddit using the public JSON API.
No API key required for reading public posts.

Relevant subreddits per topic type:
  - Politics/Macro : r/politics, r/worldnews, r/geopolitics
  - Finance/Economy: r/economics, r/investing, r/wallstreetbets
  - Crypto         : r/cryptocurrency, r/bitcoin, r/ethereum
  - Prediction Mkts: r/predictionmarkets, r/Polymarket
"""

import requests
import time
from typing import List, Dict

HEADERS = {"User-Agent": "PolyBot/1.0 (prediction market research bot)"}

# ── Subreddit map by topic category ──────────────────────────
SUBREDDIT_MAP = {
    "politics"   : ["politics", "worldnews", "geopolitics"],
    "economics"  : ["economics", "investing", "finance"],
    "crypto"     : ["CryptoCurrency", "Bitcoin", "ethereum"],
    "prediction" : ["predictionmarkets", "Polymarket"],
    "general"    : ["news", "worldnews"],
}


def _classify_topic(keywords: List[str]) -> List[str]:
    """Pick the most relevant subreddits based on keywords."""
    kw_lower = [k.lower() for k in keywords]
    subs = set(SUBREDDIT_MAP["general"])

    crypto_kw  = ["bitcoin", "btc", "crypto", "ethereum", "eth", "blockchain"]
    econ_kw    = ["fed", "rate", "inflation", "gdp", "recession", "economy", "market"]
    pol_kw     = ["election", "president", "congress", "senate", "government", "war", "ceasefire"]

    for kw in kw_lower:
        if any(c in kw for c in crypto_kw):
            subs.update(SUBREDDIT_MAP["crypto"])
        if any(e in kw for e in econ_kw):
            subs.update(SUBREDDIT_MAP["economics"])
        if any(p in kw for p in pol_kw):
            subs.update(SUBREDDIT_MAP["politics"])

    # Always include prediction market subs
    subs.update(SUBREDDIT_MAP["prediction"])
    return list(subs)


def _fetch_subreddit(subreddit: str, query: str, limit: int = 15) -> List[Dict]:
    """Search a specific subreddit for a query via Reddit's public JSON API."""
    url = f"https://www.reddit.com/r/{subreddit}/search.json"
    params = {
        "q"       : query,
        "sort"    : "new",
        "limit"   : limit,
        "restrict_sr": True,
        "t"       : "week",   # Posts from the last week
    }
    try:
        resp = requests.get(url, headers=HEADERS, params=params, timeout=8)
        resp.raise_for_status()
        data = resp.json()
        posts = []
        for post in data.get("data", {}).get("children", []):
            d = post.get("data", {})
            posts.append({
                "source"   : f"Reddit r/{subreddit}",
                "title"    : d.get("title", ""),
                "summary"  : d.get("selftext", "")[:300],
                "url"      : f"https://reddit.com{d.get('permalink', '')}",
                "score"    : d.get("score", 0),      # Upvotes
                "comments" : d.get("num_comments", 0),
                "published": None,
                "text"     : f"{d.get('title', '')}. {d.get('selftext', '')[:200]}",
            })
        return posts
    except Exception as e:
        print(f"  [Reddit] r/{subreddit} failed: {e}")
        return []


def fetch_reddit(keywords: List[str], query: str, limit_per_sub: int = 10) -> List[Dict]:
    """
    Fetch Reddit posts across relevant subreddits.
    Adds a small delay between requests to be polite to Reddit's API.
    """
    subreddits = _classify_topic(keywords)
    all_posts  = []

    for sub in subreddits:
        posts = _fetch_subreddit(sub, query, limit=limit_per_sub)
        all_posts.extend(posts)
        time.sleep(0.5)   # Polite rate limiting

    # Sort by Reddit score (most upvoted first — community consensus)
    all_posts.sort(key=lambda x: x.get("score", 0), reverse=True)

    # Deduplicate by title
    seen, unique = set(), []
    for p in all_posts:
        key = p["title"].lower()[:60]
        if key not in seen:
            seen.add(key)
            unique.append(p)

    print(f"  [Reddit] {len(unique)} posts from {len(subreddits)} subreddits")
    return unique
