"""Company news from Google News RSS (free, no key), Nigeria edition."""
import email.utils
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import requests

UA = {"User-Agent": "ngx-watchlist/1.0 (personal price alert script)"}

# Words that often signal price-moving news. Matching headlines are marked with a flag.
MOVERS = [
    "profit", "loss", "earnings", "result", "dividend", "revenue", "guidance", "warning",
    "rights issue", "recapitali", "acquisition", "merger", "takeover", "stake", "sell-off",
    "resign", "appoint", "ceo", "md ", "sanction", "fine", "probe", "efcc", "sec ", "cbn",
    "lawsuit", "court", "suspend", "delist", "downgrade", "upgrade", "fx", "devaluation",
    "naira", "tax", "strike", "shutdown", "outage", "fire", "spill", "license", "licence",
]


def build_query(terms, days):
    q = " OR ".join(f'"{t}"' for t in terms)
    return f"({q}) when:{days}d"


def parse_rss(xml_text, limit):
    items = []
    root = ET.fromstring(xml_text)
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        source = (it.findtext("source") or "").strip()
        pub = it.findtext("pubDate")
        when = None
        if pub:
            try:
                when = email.utils.parsedate_to_datetime(pub)
            except (TypeError, ValueError):
                when = None
        # Google appends " - Source" to titles; strip it when we have the source separately.
        if source and title.endswith(" - " + source):
            title = title[: -(len(source) + 3)]
        low = title.lower() + " "
        items.append({
            "title": title,
            "link": link,
            "source": source,
            "published": when,
            "flag": any(w in low for w in MOVERS),
        })
    items.sort(key=lambda x: x["published"] or datetime(1970, 1, 1, tzinfo=timezone.utc), reverse=True)
    return items[:limit]


def company_news(terms, days=7, limit=3):
    url = (
        "https://news.google.com/rss/search?q="
        + quote_plus(build_query(terms, days))
        + "&hl=en-NG&gl=NG&ceid=NG:en"
    )
    try:
        r = requests.get(url, headers=UA, timeout=30)
        r.raise_for_status()
        items = parse_rss(r.text, limit)
    except Exception as e:  # noqa: BLE001
        print(f"News lookup failed for {terms}: {e}")
        return []
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return [i for i in items if i["published"] is None or i["published"] >= cutoff]
