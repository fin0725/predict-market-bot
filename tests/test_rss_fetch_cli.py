"""Tests for the rss_fetch CLI wrapper (stdlib XML parser)."""
import json
import sys

import pytest

from scripts.rss_fetch import (
    google_news_url,
    parse_feed,
    main as cli_main,
)


RSS_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Sample Feed</title>
    <item>
      <title>Fed signals cut</title>
      <description>Summary one</description>
      <link>https://example.com/1</link>
      <pubDate>Fri, 17 Apr 2026 09:00:00 +0000</pubDate>
    </item>
    <item>
      <title>CPI beats expectations</title>
      <description>Summary two</description>
      <link>https://example.com/2</link>
      <pubDate>Fri, 17 Apr 2026 10:00:00 +0000</pubDate>
    </item>
  </channel>
</rss>
"""

ATOM_SAMPLE = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Sample</title>
  <entry>
    <title>Atom headline</title>
    <summary>Atom body</summary>
    <link href="https://example.com/atom/1"/>
    <published>2026-04-17T09:00:00Z</published>
  </entry>
</feed>
"""


def test_google_news_url_encodes_query():
    url = google_news_url("Fed cut rates")
    assert "Fed+cut+rates" in url
    assert url.startswith("https://news.google.com/rss/search")


def test_parse_feed_rss_two_extracts_items():
    items = parse_feed(RSS_SAMPLE, "Sample")
    assert len(items) == 2
    first = items[0]
    assert first["title"] == "Fed signals cut"
    assert first["summary"] == "Summary one"
    assert first["url"] == "https://example.com/1"
    assert first["source"] == "Sample"
    assert first["published"].startswith("2026-04-17")


def test_parse_feed_atom_uses_href_attribute():
    items = parse_feed(ATOM_SAMPLE, "AtomSrc")
    assert len(items) == 1
    assert items[0]["title"] == "Atom headline"
    assert items[0]["url"] == "https://example.com/atom/1"
    assert items[0]["published"].startswith("2026-04-17")


def test_parse_feed_respects_limit():
    items = parse_feed(RSS_SAMPLE, "Sample", limit=1)
    assert len(items) == 1


def test_parse_feed_handles_malformed_xml(capsys):
    items = parse_feed(b"<<not xml>>", "Broken")
    assert items == []
    # Warning should land on stderr — don't let it crash the caller
    err = capsys.readouterr().err
    assert "Broken" in err


def test_cli_outputs_valid_json(monkeypatch, capsys):
    monkeypatch.setattr(
        "scripts.rss_fetch.fetch_google_news",
        lambda q: [
            {"source": "Google News", "title": "Headline 1",
             "summary": "Sum", "url": "https://x/1", "published": None},
        ],
    )
    monkeypatch.setattr("scripts.rss_fetch.fetch_static_feeds", lambda: [])

    monkeypatch.setattr(
        sys, "argv",
        ["rss_fetch.py", "--question", "Fed cut rates", "--limit", "3"],
    )
    cli_main()
    out = capsys.readouterr().out
    data = json.loads(out)
    assert "headlines" in data
    assert isinstance(data["headlines"], list)
    assert "question" in data


def test_cli_deduplicates_by_title_prefix(monkeypatch, capsys):
    dup = [
        {"source": "A", "title": "Same headline text here", "summary": "", "url": "", "published": None},
        {"source": "B", "title": "Same headline text here", "summary": "", "url": "", "published": None},
        {"source": "C", "title": "Different text",          "summary": "", "url": "", "published": None},
    ]
    monkeypatch.setattr("scripts.rss_fetch.fetch_google_news", lambda q: dup)
    monkeypatch.setattr("scripts.rss_fetch.fetch_static_feeds", lambda: [])
    monkeypatch.setattr(sys, "argv", ["rss_fetch.py", "--question", "q", "--limit", "5"])
    cli_main()
    data = json.loads(capsys.readouterr().out)
    assert data["count"] == 2
