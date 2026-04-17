"""Tests for the rss_fetch CLI wrapper."""
import json
import sys
from unittest.mock import MagicMock, patch

import pytest

from scripts.rss_fetch import (
    google_news_url,
    parse_entry,
    fetch_google_news,
    main as cli_main,
)


def test_google_news_url_encodes_query():
    url = google_news_url("Fed cut rates")
    assert "Fed+cut+rates" in url
    assert url.startswith("https://news.google.com/rss/search")


def test_parse_entry_extracts_required_fields():
    entry = MagicMock()
    entry.get = lambda k, default="": {
        "title": "Fed signals cut",
        "summary": "Some summary",
        "link": "https://example.com/x",
    }.get(k, default)
    entry.published_parsed = (2026, 4, 17, 9, 0, 0, 0, 0, 0)
    article = parse_entry(entry, "Reuters")
    assert article["title"] == "Fed signals cut"
    assert article["url"] == "https://example.com/x"
    assert article["source"] == "Reuters"
    assert article["published"].startswith("2026-04-17")
    # No sentiment fields
    assert "sentiment" not in article
    assert "compound" not in article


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
