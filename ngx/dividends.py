"""Find dividend and results news for watchlist companies and label it confirmed or speculative.

Sources:
  * Google News (free) - news reports, including reports of NGX filings.
  * X / Twitter (optional, paid per post) - social chatter. Always speculative unless the post
    links to an official NGX filing.
"""
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import quote_plus

import requests

from ngx.news import parse_rss

UA = {"User-Agent": "ngx-watchlist/1.0 (personal dividend alert script)"}

SPECULATIVE = re.compile(
    r"\b(expect\w*|could|may|might|likely|poised|tipped|set to|projected|projection|forecast\w*|"
    r"estimate\w*|analysts?|potential|possible|anticipat\w*|rumou?r\w*|speculat\w*|hints?|"
    r"plans? to|eyes|mulls?|considering|outlook|prospects?|bets?|predict\w*)\b", re.I)
CONFIRMED = re.compile(
    r"\b(declar\w*|recommend\w*|propos\w*|approv\w*|announc\w* .{0,30}dividend|"
    r"(final|interim|special) dividend of|dividend of|pays?|paying|payout of|"
    r"qualification date|closure of register|register closure|record date)\b", re.I)
DIVIDEND = re.compile(r"\bdividends?\b|\bpayout\b", re.I)
RESULTS = re.compile(
    r"\b(results?|earnings|profit|loss|turnover|revenue)\b.*\b(fy|full[- ]year|h1|half[- ]year|"
    r"q[1-4]|9m|nine[- ]month|20\d\d)\b|\b(fy|h1|q[1-4]|9m)\s?20\d\d\b.*\b(results?|profit|earnings)\b",
    re.I)
_BIG = r"(?![\d,])(?!\.\d)(?!\s?(?:bn|billion|trn|trillion|tn|m|mn|million)\b)"
AMOUNT = re.compile(
    r"(?<![A-Za-z])(?:N|₦|NGN)\s?\d[\d,]*(?:\.\d+)?" + _BIG
    + r"|\b\d+(?:\.\d+)?\s?(?i:kobo)\b"
    + r"|(?<![A-Za-z])(?:US\$|\$)\s?\d+(?:\.\d+)?" + _BIG
    + r"|\b\d+(?:\.\d+)?\s?(?i:(?:US\s)?cents?)\b")


def item_id(text):
    return hashlib.sha1(text.strip().lower().encode("utf-8")).hexdigest()[:16]


def classify(text, link=""):
    """Return 'confirmed', 'speculative', 'results' or None."""
    official = "ngxgroup.com" in (link or "")
    has_div = bool(DIVIDEND.search(text))
    if has_div:
        if official:
            return "confirmed"
        if SPECULATIVE.search(text):
            return "speculative"
        if CONFIRMED.search(text) or AMOUNT.search(text):
            return "confirmed"
        return "speculative"
    if RESULTS.search(text):
        return "results"
    return None


def amount_in(text):
    m = AMOUNT.search(text)
    return m.group(0) if m else ""


def match_companies(text, watch):
    low = text.lower()
    hits = []
    for w in watch:
        for term in w["news_terms"]:
            if re.search(r"(?<![a-z])" + re.escape(term.lower()) + r"(?![a-z])", low):
                hits.append(w)
                break
    return hits


def _batches(watch, size=6):
    for i in range(0, len(watch), size):
        yield watch[i:i + size]


def google_news_items(watch, days=2):
    """Search Google News for dividend/results news, a few companies per request."""
    items = []
    for batch in _batches(watch):
        names = " OR ".join(f'"{w["news_terms"][0]}"' for w in batch)
        q = f"({names}) (dividend OR results OR profit) when:{days}d"
        url = ("https://news.google.com/rss/search?q=" + quote_plus(q)
               + "&hl=en-NG&gl=NG&ceid=NG:en")
        try:
            r = requests.get(url, headers=UA, timeout=30)
            r.raise_for_status()
            for n in parse_rss(r.text, limit=40):
                n["channel"] = "News"
                items.append(n)
        except Exception as e:  # noqa: BLE001
            print(f"Google News failed for batch {[w['ticker'] for w in batch]}: {e}")
    return items


def x_items(watch, token, since_ids, budget):
    """Search recent X posts mentioning dividends. Returns (items, new_since_ids, posts_used)."""
    items, used = [], 0
    new_since = dict(since_ids)
    for i, batch in enumerate(_batches(watch, size=8)):
        if used >= budget:
            break
        names = " OR ".join(f'"{w["news_terms"][0]}"' for w in batch)
        params = {
            "query": f"({names}) dividend -is:retweet lang:en",
            "max_results": max(10, min(100, budget - used)),
            "tweet.fields": "created_at,entities",
        }
        key = f"batch{i}"
        if new_since.get(key):
            params["since_id"] = new_since[key]
        try:
            r = requests.get("https://api.x.com/2/tweets/search/recent", params=params,
                             headers={**UA, "Authorization": f"Bearer {token}"}, timeout=30)
            r.raise_for_status()
            data = r.json()
        except Exception as e:  # noqa: BLE001
            print(f"X search failed: {e}")
            continue
        posts = data.get("data", [])
        used += len(posts)
        if data.get("meta", {}).get("newest_id"):
            new_since[key] = data["meta"]["newest_id"]
        for p in posts:
            urls = [u.get("expanded_url", "") for u in p.get("entities", {}).get("urls", [])]
            official = next((u for u in urls if "ngxgroup.com" in u), "")
            when = None
            if p.get("created_at"):
                when = datetime.fromisoformat(p["created_at"].replace("Z", "+00:00"))
            items.append({
                "title": " ".join(p.get("text", "").split())[:280],
                "link": official or f"https://x.com/i/web/status/{p['id']}",
                "source": "X",
                "published": when,
                "channel": "X",
            })
    return items, new_since, used


def label(kind):
    return {"confirmed": "CONFIRMED", "speculative": "SPECULATIVE", "results": "RESULTS"}[kind]


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="minutes")
