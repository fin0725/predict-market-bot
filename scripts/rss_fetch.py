"""
CLI wrapper that fetches raw RSS/Google-News headlines for a market question.

Usage:
  python scripts/rss_fetch.py --question "Will the Fed cut rates?" --limit 10

Outputs JSON to stdout. NO sentiment scoring or relevance filtering.

Uses stdlib only — no feedparser. The feedparser==6.0.11 pin had a
transitive sgmllib3k dependency that fails to build on Python 3.11+ in
the cloud routine environment, which took rss_fetch offline on 2026-04-18.
RSS 2.0 and Atom are both just XML, so urllib + ElementTree is enough.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional
from xml.etree import ElementTree as ET

STATIC_FEEDS = {
    "Reuters World":    "https://feeds.reuters.com/reuters/worldNews",
    "Reuters Business": "https://feeds.reuters.com/reuters/businessNews",
    "BBC World":        "http://feeds.bbci.co.uk/news/world/rss.xml",
    "BBC Business":     "http://feeds.bbci.co.uk/news/business/rss.xml",
}

TIMEOUT_SECONDS = 10
USER_AGENT = "PolyBot-RSS/1.0 (+https://github.com/fin0725/predict-market-bot)"
ATOM_NS = "{http://www.w3.org/2005/Atom}"


def google_news_url(query: str) -> str:
    q = urllib.parse.quote_plus(query)
    return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"


def _parse_pub_date(text: Optional[str]) -> Optional[str]:
    """RSS 2.0 uses RFC 2822 dates; Atom uses ISO 8601. Try both."""
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def _text(node: Optional[ET.Element]) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _parse_rss_item(item: ET.Element, source_name: str) -> Dict:
    return {
        "source": source_name,
        "title": _text(item.find("title")),
        "summary": _text(item.find("description")),
        "url": _text(item.find("link")),
        "published": _parse_pub_date(_text(item.find("pubDate"))),
    }


def _parse_atom_entry(entry: ET.Element, source_name: str) -> Dict:
    link_el = entry.find(f"{ATOM_NS}link")
    url = ""
    if link_el is not None:
        url = link_el.get("href") or _text(link_el)
    return {
        "source": source_name,
        "title": _text(entry.find(f"{ATOM_NS}title")),
        "summary": _text(entry.find(f"{ATOM_NS}summary")),
        "url": url,
        "published": _parse_pub_date(_text(entry.find(f"{ATOM_NS}published"))),
    }


def parse_feed(xml_bytes: bytes, source_name: str, limit: int = 20) -> List[Dict]:
    """Parse RSS 2.0 or Atom bytes into a flat list of entries."""
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        print(f"[WARN] {source_name}: malformed XML — {e}", file=sys.stderr)
        return []

    out: List[Dict] = []
    # RSS 2.0: <rss><channel><item>...</item></channel></rss>
    for item in root.iter("item"):
        out.append(_parse_rss_item(item, source_name))
        if len(out) >= limit:
            return out
    # Atom: <feed><entry>...</entry></feed>
    for entry in root.iter(f"{ATOM_NS}entry"):
        out.append(_parse_atom_entry(entry, source_name))
        if len(out) >= limit:
            return out
    return out


def _fetch(url: str) -> Optional[bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            return resp.read()
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as e:
        print(f"[WARN] fetch failed {url}: {e}", file=sys.stderr)
        return None


def fetch_static_feeds() -> List[Dict]:
    out: List[Dict] = []
    for name, url in STATIC_FEEDS.items():
        data = _fetch(url)
        if data:
            out.extend(parse_feed(data, name, limit=20))
    return out


def fetch_google_news(query: str) -> List[Dict]:
    data = _fetch(google_news_url(query))
    if not data:
        return []
    return parse_feed(data, "Google News", limit=50)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch raw news headlines for a market.")
    parser.add_argument("--question", required=True)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    headlines = fetch_google_news(args.question) + fetch_static_feeds()

    # Deduplicate by title prefix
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
