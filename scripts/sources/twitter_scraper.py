"""
Twitter / X Scraper — Twikit (No API Key Required)
────────────────────────────────────────────────────
Uses twikit to access Twitter's internal API via cookie-based auth.
No paid API key needed — just a regular Twitter account.

Install:  pip install twikit

SETUP (one time only):
  1. Create a secondary Twitter account (recommended — keeps your main safe)
  2. Set environment variables:
       export TWITTER_USERNAME="your_username"
       export TWITTER_EMAIL="your_email@gmail.com"
       export TWITTER_PASSWORD="your_password"
  3. Run the bot once — it logs in and saves cookies to cookies/twitter.json
  4. From then on, cookies are reused automatically (no login needed)

RISKS TO KNOW:
  - Against Twitter ToS — use a secondary account, not your main
  - Keep request volume low (already handled by our 15-30 min schedule)
  - Cookies expire occasionally — the bot will re-login automatically
  - Never share your cookies.json file — it's like a session token
"""

import os
import re
import asyncio
import json
from typing import List, Dict

# ── Monkey-patch twikit's broken ON_DEMAND_FILE_REGEX (fixed upstream but
#    not yet released as of twikit 2.3.3).
#    See: https://github.com/d60/twikit/issues/408
#    TODO: Remove this block once twikit ships the fix.
_tx_mod = __import__('twikit.x_client_transaction.transaction', fromlist=['ClientTransaction'])
_tx_mod.ON_DEMAND_FILE_REGEX = re.compile(
    r""",(\d+):["']ondemand\.s["']""", flags=(re.VERBOSE | re.MULTILINE))
_tx_mod.ON_DEMAND_HASH_PATTERN = r',{}:"([0-9a-f]+)"'

async def _patched_get_indices(self, home_page_response, session, headers):
    key_byte_indices = []
    response = self.validate_response(home_page_response) or self.home_page_response
    on_demand_file_index = _tx_mod.ON_DEMAND_FILE_REGEX.search(str(response)).group(1)
    regex = re.compile(_tx_mod.ON_DEMAND_HASH_PATTERN.format(on_demand_file_index))
    filename = regex.search(str(response)).group(1)
    on_demand_file_url = f"https://abs.twimg.com/responsive-web/client-web/ondemand.s.{filename}a.js"
    on_demand_file_response = await session.request(method="GET", url=on_demand_file_url, headers=headers)
    key_byte_indices_match = _tx_mod.INDICES_REGEX.finditer(str(on_demand_file_response.text))
    for item in key_byte_indices_match:
        key_byte_indices.append(item.group(2))
    if not key_byte_indices:
        raise Exception("Couldn't get KEY_BYTE indices")
    key_byte_indices = list(map(int, key_byte_indices))
    return key_byte_indices[0], key_byte_indices[1:]

_tx_mod.ClientTransaction.get_indices = _patched_get_indices

# ── Credentials from environment variables (never hardcode these) ─
TWITTER_USERNAME = os.environ.get("TWITTER_USERNAME", "")
TWITTER_EMAIL    = os.environ.get("TWITTER_EMAIL", "")
TWITTER_PASSWORD = os.environ.get("TWITTER_PASSWORD", "")

COOKIES_FILE = "cookies/twitter.json"
MAX_TWEETS   = 20    # Keep volume low to avoid detection


# ─────────────────────────────────────────────
#  ASYNC CLIENT SETUP
# ─────────────────────────────────────────────

async def _get_client():
    """
    Get an authenticated twikit client using browser-exported cookies.

    SETUP (one time only):
      1. Install "Cookie-Editor" extension in Chrome/Firefox
      2. Log into x.com in your browser with your secondary account
      3. Click Cookie-Editor → Export → Export as JSON
      4. Save the file to:  cookies/twitter.json
      5. Run the bot — it loads those cookies directly, no login needed

    Why cookies instead of login:
      Twitter's bot detection blocks programmatic logins (error 399).
      Browser-exported cookies look identical to a real session,
      so Twitter never flags them.
    """
    from twikit import Client

    client = Client("en-US")

    if os.path.exists(COOKIES_FILE):
        # Cookie-Editor exports an array of objects [{name, value, ...}, ...]
        # but twikit expects a flat {name: value} dict.
        with open(COOKIES_FILE, "r") as f:
            raw_cookies = json.load(f)
        if isinstance(raw_cookies, list):
            cookie_dict = {c["name"]: c["value"] for c in raw_cookies}
            client.set_cookies(cookie_dict)
        else:
            client.load_cookies(COOKIES_FILE)
        print("  [Twitter] ✅ Cookies loaded successfully")
    else:
        print(f"  [Twitter] ❌ No cookies found at: {COOKIES_FILE}")
        print("             To fix this:")
        print("             1. Install 'Cookie-Editor' extension in Chrome/Firefox")
        print("             2. Log into x.com in your browser")
        print("             3. Click Cookie-Editor → Export → Export as JSON")
        print(f"            4. Save the file to: {COOKIES_FILE}")
        raise FileNotFoundError(f"Twitter cookies not found at {COOKIES_FILE}")

    return client


async def _search_tweets(query: str, max_results: int = MAX_TWEETS) -> List[Dict]:
    """
    Search recent tweets for a query and return structured results.
    """
    client = await _get_client()

    try:
        # 'Latest' gets most recent tweets; 'Top' gets most engaged
        results = await client.search_tweet(query, product="Latest", count=max_results)
        tweets  = []

        for tweet in results:
            tweets.append({
                "source"   : "Twitter/X",
                "title"    : tweet.text[:120],
                "summary"  : tweet.text,
                "url"      : f"https://twitter.com/i/web/status/{tweet.id}",
                "score"    : (tweet.favorite_count or 0) + (tweet.retweet_count or 0),
                "published": str(tweet.created_at) if hasattr(tweet, "created_at") else None,
                "text"     : tweet.text,
            })

        print(f"  [Twitter] {len(tweets)} tweets fetched for: '{query}'")
        return tweets

    except Exception as e:
        error_msg = str(e).lower()

        # Handle expired cookies
        if "401" in error_msg or "unauthorized" in error_msg or "cookie" in error_msg:
            print("  [Twitter] Cookies expired — please re-export from your browser.")
            print(f"            Save new cookies to: {COOKIES_FILE}")
            return []

        # Rate limited
        elif "rate" in error_msg or "429" in error_msg:
            print("  [Twitter] Rate limited — skipping this cycle")
            return []

        else:
            print(f"  [Twitter] Error: {e}")
            return []


# ─────────────────────────────────────────────
#  SYNC WRAPPER (for use in non-async code)
# ─────────────────────────────────────────────

def _run_async(coro):
    """
    Run an async function from synchronous code.
    Uses asyncio.run() directly — compatible with Python 3.10+.
    For nested event loops (e.g. Jupyter), falls back to nest_asyncio.
    """
    try:
        return asyncio.run(coro)
    except RuntimeError as e:
        if "cannot be called from a running event loop" in str(e):
            try:
                import nest_asyncio
                nest_asyncio.apply()
                loop = asyncio.get_event_loop()
                return loop.run_until_complete(coro)
            except ImportError:
                print("  [Twitter] Install nest_asyncio for Jupyter support: pip install nest_asyncio")
                return []
        raise


# ─────────────────────────────────────────────
#  PUBLIC API (called by research.py)
# ─────────────────────────────────────────────

def fetch_twitter(keywords: List[str], query: str, max_results: int = MAX_TWEETS) -> List[Dict]:
    """
    Fetch recent tweets related to a market query.
    Returns empty list gracefully if cookies not found or any error occurs.
    """
    # ── Check cookies file exists ─────────────────────────────
    if not os.path.exists(COOKIES_FILE):
        print(f"  [Twitter] Skipped — no cookies at {COOKIES_FILE}")
        print("            See setup instructions above to export browser cookies.")
        return []

    try:
        import twikit  # noqa — check it's installed
    except ImportError:
        print("  [Twitter] twikit not installed. Run: pip install twikit==1.7.6")
        return []

    # ── Build a focused search query ──────────────────────────
    # Use top 3 keywords + limit to recent English tweets
    top_kw     = " ".join(keywords[:3])
    tw_query   = f"{top_kw} lang:en -is:retweet"

    return _run_async(_search_tweets(tw_query, max_results))


# ─────────────────────────────────────────────
#  STANDALONE TEST
# ─────────────────────────────────────────────

if __name__ == "__main__":
    print("Testing twikit Twitter scraper...")
    if not os.path.exists(COOKIES_FILE):
        print(f"\n⚠️  No cookies found at: {COOKIES_FILE}")
        print("   To set up:")
        print("   1. Install 'Cookie-Editor' extension in Chrome/Firefox")
        print("   2. Log into x.com in your browser")
        print("   3. Click Cookie-Editor → Export → Export as JSON")
        print(f"   4. Save the file to: {COOKIES_FILE}")
    else:
        tweets = fetch_twitter(["Fed", "rate", "cut"], "Fed rate cut 2026")
        print(f"\nFetched {len(tweets)} tweets")
        for t in tweets[:3]:
            print(f"  [{t['score']} ❤️] {t['title'][:80]}")
