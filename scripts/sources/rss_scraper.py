"""
RSS & Google News Scraper
─────────────────────────
Fetches relevant headlines from RSS feeds and Google News.
No API key required. Free to use.
"""

import feedparser
import re
from datetime import datetime, timezone, timedelta
from typing import List, Dict

# ── Feed sources ──────────────────────────────────────────────
RSS_FEEDS = {
    "Reuters World":    "https://feeds.reuters.com/reuters/worldNews",
    "Reuters Business": "https://feeds.reuters.com/reuters/businessNews",
    "BBC World":        "http://feeds.bbci.co.uk/news/world/rss.xml",
    "BBC Business":     "http://feeds.bbci.co.uk/news/business/rss.xml",
    "AP News":          "https://rsshub.app/apnews/topics/ap-top-news",
}


def google_news_url(query: str) -> str:
    """Build a Google News RSS URL for a specific search query."""
    q = query.replace(" ", "+")
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def _parse_entry(entry: dict, source_name: str) -> Dict:
    """Normalise a feedparser entry into a standard article dict."""
    published = None
    if hasattr(entry, "published_parsed") and entry.published_parsed:
        try:
            published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
        except Exception:
            pass

    return {
        "source"   : source_name,
        "title"    : entry.get("title", ""),
        "summary"  : entry.get("summary", ""),
        "url"      : entry.get("link", ""),
        "published": published.isoformat() if published else None,
        "text"     : f"{entry.get('title', '')}. {entry.get('summary', '')}",
    }


def _is_relevant(article: Dict, keywords: List[str]) -> bool:
    """Return True if any keyword appears in the title or summary."""
    text = (article["title"] + " " + article["summary"]).lower()
    return any(kw.lower() in text for kw in keywords)


def _is_recent(article: Dict, max_hours: int = 48) -> bool:
    """Return True if article was published within the last `max_hours`."""
    if not article.get("published"):
        return True   # No date → keep it rather than discard
    try:
        pub = datetime.fromisoformat(article["published"])
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max_hours)
        return pub >= cutoff
    except Exception:
        return True


def fetch_rss(keywords: List[str], max_hours: int = 48) -> List[Dict]:
    """
    Fetch recent articles from static RSS feeds and filter by keywords.
    """
    articles = []
    for name, url in RSS_FEEDS.items():
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries:
                article = _parse_entry(entry, name)
                if _is_relevant(article, keywords) and _is_recent(article, max_hours):
                    articles.append(article)
        except Exception as e:
            print(f"  [RSS] Failed to fetch {name}: {e}")

    return articles


def fetch_google_news(query: str, max_hours: int = 48) -> List[Dict]:
    """
    Fetch articles from Google News RSS for a specific query string.
    """
    articles = []
    url = google_news_url(query)
    try:
        feed = feedparser.parse(url)
        for entry in feed.entries:
            article = _parse_entry(entry, "Google News")
            if _is_recent(article, max_hours):
                articles.append(article)
    except Exception as e:
        print(f"  [Google News] Failed: {e}")

    return articles


def fetch_all_news(keywords: List[str], query: str, max_hours: int = 48) -> List[Dict]:
    """
    Combined fetch: RSS feeds + Google News, deduplicated by title.
    """
    rss_articles  = fetch_rss(keywords, max_hours)
    gnews_articles = fetch_google_news(query, max_hours)
    all_articles  = rss_articles + gnews_articles

    # Deduplicate by title (normalised)
    seen   = set()
    unique = []
    for a in all_articles:
        key = re.sub(r'\W+', '', a["title"].lower()[:50])
        if key not in seen:
            seen.add(key)
            unique.append(a)

    return unique
