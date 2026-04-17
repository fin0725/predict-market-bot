"""
CLI wrapper that fetches raw Reddit posts/comments for a market question.

Usage:
  python scripts/reddit_fetch.py --question "Will the Fed cut rates?" --limit 5

Outputs JSON to stdout. NO sentiment scoring — Claude interprets the data.
"""
import argparse
import json
import sys
import time
from typing import Dict, List

import requests

HEADERS = {"User-Agent": "PolyBot/2.0 (research bot)"}

SUBREDDIT_MAP = {
    "politics":   ["politics", "worldnews", "geopolitics"],
    "economics":  ["economics", "investing", "finance"],
    "crypto":     ["CryptoCurrency", "Bitcoin", "ethereum"],
    "prediction": ["predictionmarkets", "Polymarket"],
    "general":    ["news", "worldnews"],
}

CRYPTO_KW = ("bitcoin", "btc", "crypto", "ethereum", "eth", "blockchain")
ECON_KW = ("fed", "rate", "inflation", "gdp", "recession", "economy", "market")
POL_KW = ("election", "president", "congress", "senate", "government", "war", "ceasefire")


def classify_subreddits(question: str) -> List[str]:
    """Pick relevant subreddits based on the question text."""
    q = question.lower()
    subs = set(SUBREDDIT_MAP["general"])
    if any(k in q for k in CRYPTO_KW):
        subs.update(SUBREDDIT_MAP["crypto"])
    if any(k in q for k in ECON_KW):
        subs.update(SUBREDDIT_MAP["economics"])
    if any(k in q for k in POL_KW):
        subs.update(SUBREDDIT_MAP["politics"])
    subs.update(SUBREDDIT_MAP["prediction"])
    return sorted(subs)


def fetch_subreddit(subreddit: str, query: str, limit: int = 10) -> List[Dict]:
    """Search a subreddit. Returns raw post dicts (no sentiment)."""
    url = f"https://www.reddit.com/r/{subreddit}/search.json"
    params = {
        "q": query,
        "sort": "top",
        "limit": limit,
        "restrict_sr": "true",
        "t": "week",
    }
    try:
        resp = requests.get(url, headers=HEADERS, params=params, timeout=8)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        print(f"[WARN] r/{subreddit} fetch failed: {e}", file=sys.stderr)
        return []

    posts = []
    for child in data.get("data", {}).get("children", []):
        d = child.get("data", {})
        posts.append({
            "subreddit": d.get("subreddit", subreddit),
            "title": d.get("title", ""),
            "body": d.get("selftext", "")[:1000],
            "score": d.get("score", 0),
            "upvote_ratio": d.get("upvote_ratio", 0.0),
            "num_comments": d.get("num_comments", 0),
            "url": f"https://reddit.com{d.get('permalink', '')}",
            "created_utc": d.get("created_utc", 0),
            "top_comments": [],   # populated by --with-comments flag (future)
        })
    return posts


def build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Fetch raw Reddit posts for a market question.")
    p.add_argument("--question", required=True, help="The market question text.")
    p.add_argument("--limit", type=int, default=5, help="Posts per subreddit.")
    p.add_argument("--max-subreddits", type=int, default=6, help="Cap on subreddits hit.")
    return p


def main() -> None:
    args = build_argparser().parse_args()
    subs = classify_subreddits(args.question)[: args.max_subreddits]
    all_posts = []
    for sub in subs:
        posts = fetch_subreddit(sub, args.question, limit=args.limit)
        all_posts.extend(posts)
        time.sleep(0.5)   # polite throttling

    # Deduplicate by title
    seen, unique = set(), []
    for p in all_posts:
        key = p["title"].lower()[:60]
        if key in seen:
            continue
        seen.add(key)
        unique.append(p)

    output = {
        "question": args.question,
        "subreddits": subs,
        "posts": unique,
        "count": len(unique),
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
