"""Tests for the reddit_fetch CLI wrapper."""
import json
import subprocess
import sys
from unittest.mock import patch, MagicMock

import pytest

from scripts.reddit_fetch import (
    classify_subreddits,
    fetch_subreddit,
    main as cli_main,
    build_argparser,
)


def test_classify_subreddits_picks_economics_for_fed():
    subs = classify_subreddits("Will the Fed cut rates before June?")
    assert "economics" in subs
    assert "predictionmarkets" in subs


def test_classify_subreddits_picks_crypto_for_bitcoin():
    subs = classify_subreddits("Will Bitcoin reach 200k this year?")
    assert any(s in subs for s in ("CryptoCurrency", "Bitcoin"))


def test_fetch_subreddit_returns_raw_post_data(monkeypatch):
    fake = {
        "data": {
            "children": [
                {"data": {
                    "title": "Fed signals cut",
                    "selftext": "Body text here",
                    "permalink": "/r/economics/post1",
                    "score": 312,
                    "upvote_ratio": 0.91,
                    "num_comments": 47,
                    "subreddit": "economics",
                    "created_utc": 1_712_000_000,
                }},
            ]
        }
    }

    def fake_get(*args, **kwargs):
        resp = MagicMock()
        resp.json.return_value = fake
        resp.raise_for_status = MagicMock()
        return resp

    monkeypatch.setattr("scripts.reddit_fetch.requests.get", fake_get)

    posts = fetch_subreddit("economics", "Fed cut rates", limit=5)
    assert len(posts) == 1
    p = posts[0]
    assert p["title"] == "Fed signals cut"
    assert p["score"] == 312
    assert p["upvote_ratio"] == 0.91
    assert p["num_comments"] == 47
    assert "sentiment" not in p   # CRITICAL: no VADER
    assert "compound" not in p


def test_cli_outputs_valid_json(monkeypatch, capsys):
    monkeypatch.setattr(
        "scripts.reddit_fetch.fetch_subreddit",
        lambda sub, q, limit: [{
            "subreddit": sub,
            "title": "Test post",
            "body": "",
            "score": 10,
            "upvote_ratio": 0.8,
            "num_comments": 3,
            "url": "https://reddit.com/x",
            "created_utc": 1_712_000_000,
            "top_comments": [],
        }],
    )

    monkeypatch.setattr(
        sys, "argv",
        ["reddit_fetch.py", "--question", "Will Fed cut?", "--limit", "2"],
    )
    cli_main()
    out = capsys.readouterr().out
    data = json.loads(out)
    assert "posts" in data
    assert "subreddits" in data
    assert isinstance(data["posts"], list)
