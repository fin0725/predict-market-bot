"""
CLI wrapper that fetches raw RSS/Google-News headlines for a market question.

Usage:
  python scripts/rss_fetch.py --question "Will the Fed cut rates?" --limit 10

Outputs JSON to stdout. NO sentiment scoring or relevance filtering.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from typing import Dict, List

import feedparser

STATIC_FEEDS = {
    "Reuters World":    "https://feeds.reuters.com/reuters/worldNews",
    "Reuters Business": "https://feeds.reuters.com/reuters/businessNews",
    "BBC World":        "http://feeds.bbci.co.uk/news/world/rss.xml",
    "BBC Business":     "http://feeds.bbci.co.uk/news/business/rss.xml",
}


def google_news_url(query: str) -> str:
    q = query.replace(" ", "+")
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def parse_entry(entry, source_name: str) -> Dict:
    published = None
    if getattr(entry, "published_parsed", None):
        try:
            published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc).isoformat()
        except Exception:
            pass
    return {
        "source": source_name,
        "title": entry.get("title", ""),
        "summary": entry.get("summary", ""),
        "url": entry.get("link", ""),
        "published": published,
    }


def fetch_static_feeds() -> List[Dict]:
    out = []
    for name, url in STATIC_FEEDS.items():
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:20]:
                out.append(parse_entry(entry, name))
        except Exception as e:
            print(f"[WARN] feed {name} failed: {e}", file=sys.stderr)
    return out


def fetch_google_news(query: str) -> List[Dict]:
    out = []
    try:
        feed = feedparser.parse(google_news_url(query))
        for entry in feed.entries:
            out.append(parse_entry(entry, "Google News"))
    except Exception as e:
        print(f"[WARN] Google News failed: {e}", file=sys.stderr)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch raw news headlines for a market.")
    parser.add_argument("--question", required=True)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    headlines = fetch_google_news(args.question) + fetch_static_feeds()

    # Deduplicate by title
    seen, unique = set(), []
    for h in headlines:
        key = h["title"].lower()[:60]
        if key in seen or not key:
            continue
        seen.add(key)
        unique.append(h)
        if len(unique) >= args.limit:
            break

    print(json.dumps({
        "question": args.question,
        "headlines": unique,
        "count": len(unique),
    }, indent=2))


if __name__ == "__main__":
    main()
