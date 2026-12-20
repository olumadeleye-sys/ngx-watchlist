"""Fetch NGX share prices.

Two sources:
  * NGN Market API (free key, 3,000 calls/month) - live prices during trading hours.
  * afx.kwayisi.org/ngx - free, no key, end-of-day prices (updated in the evening).
"""
import os
import re
from datetime import date, datetime

import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "ngx-watchlist/1.0 (personal price alert script)"}
TIMEOUT = 20


def _num(text):
    text = (text or "").replace(",", "").replace("\u2212", "-").strip()
    if text in ("", "-", "—"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _quote(price, change, source, pct=None):
    if price is None:
        return None
    if pct is None and change is not None:
        prev = price - change
        pct = (change / prev * 100) if prev else None
    return {"price": price, "change": change, "pct": pct, "source": source}


# ---------------------------------------------------------------- kwayisi (EOD)
def parse_kwayisi_html(html):
    """Parse one page of https://afx.kwayisi.org/ngx/ into {ticker: quote}."""
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    for table in soup.find_all("table"):
        headers = [th.get_text(strip=True).lower() for th in table.find_all("th")]
        if not {"ticker", "price", "change"}.issubset(set(headers)):
            continue
        idx = {h: i for i, h in enumerate(headers)}
        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < len(headers):
                continue
            ticker = tds[idx["ticker"]].get_text(strip=True).upper()
            price = _num(tds[idx["price"]].get_text())
            change = _num(tds[idx["change"]].get_text())
            q = _quote(price, change if change is not None else 0.0, "kwayisi (end of day)")
            if ticker and q:
                out[ticker] = q
    return out


def parse_kwayisi_date(html):
    """The page says e.g. 'NGX TRADING SUMMARY FOR FRIDAY, DECEMBER 18, 2026'."""
    m = re.search(r"TRADING SUMMARY FOR \w+,\s+([A-Za-z]+ \d{1,2}, \d{4})", html, re.I)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1).title(), "%B %d, %Y").date().isoformat()
    except ValueError:
        return None


def fetch_kwayisi():
    """Return ({ticker: quote}, trading_date_iso or None)."""
    out = {}
    asof = None
    for page in range(1, 6):
        url = "https://afx.kwayisi.org/ngx/" + (f"?page={page}" if page > 1 else "")
        r = requests.get(url, headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        rows = parse_kwayisi_html(r.text)
        asof = asof or parse_kwayisi_date(r.text)
        new = {k: v for k, v in rows.items() if k not in out}
        if not new:
            break
        out.update(new)
        if f"page={page + 1}" not in r.text:
            break
    return out, asof


# ---------------------------------------------------------------- NGX official (EOD)
NGX_URL = ("https://doclib.ngxgroup.com/REST/api/statistics/equities/"
           "?market=&sector=&orderby=&pageSize=300&pageNo=0")


def parse_ngx_json(rows):
    """Parse the NGX official equities price list. Returns ({ticker: quote}, trading_date_iso)."""
    out, asof = {}, None
    for r in rows or []:
        ticker = str(r.get("Symbol") or "").strip().upper()
        close = r.get("ClosePrice")
        prev = r.get("PrevClosingPrice")
        if not ticker or close is None:
            continue
        close = float(close)
        prev = float(prev) if prev not in (None, 0) else None
        pct = (close / prev - 1) * 100 if prev else None
        change = (close - prev) if prev else None
        out[ticker] = {"price": close, "change": change, "pct": pct, "source": "NGX official (end of day)"}
        if r.get("TradeDate"):
            d = str(r["TradeDate"])[:10]
            asof = max(asof, d) if asof else d
    return out, asof


def fetch_ngx_official():
    r = requests.get(NGX_URL, headers={**UA, "Accept": "application/json"}, timeout=TIMEOUT)
    r.raise_for_status()
    return parse_ngx_json(r.json())


# ---------------------------------------------------------------- NGN Market (live)
def _find_company_list(obj):
    """Find the first list of dicts that have a 'symbol' key, wherever it sits in the JSON."""
    if isinstance(obj, list) and obj and isinstance(obj[0], dict) and "symbol" in obj[0]:
        return obj
    if isinstance(obj, dict):
        for v in obj.values():
            found = _find_company_list(v)
            if found:
                return found
    return None


def parse_ngnmarket_json(payload):
    out = {}
    for c in _find_company_list(payload) or []:
        ticker = str(c.get("symbol", "")).upper().strip()
        price = _num(str(c.get("current_price", c.get("price", ""))))
        change = _num(str(c.get("price_change", c.get("change", ""))))
        pct = _num(str(c.get("price_change_percent", c.get("change_percent", ""))))
        q = _quote(price, change, "NGN Market (live)", pct)
        if ticker and q:
            out[ticker] = q
    return out


def fetch_ngnmarket(api_key):
    r = requests.get(
        "https://api.ngnmarket.com/v1/companies",
        headers={**UA, "Authorization": f"Bearer {api_key}"},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    payload = r.json()
    out = parse_ngnmarket_json(payload)
    # Follow pagination if the API reports more pages (max 10 to protect the free quota).
    meta = payload.get("meta", {}) if isinstance(payload, dict) else {}
    pages = meta.get("total_pages") or meta.get("pages") or 1
    for page in range(2, min(int(pages), 10) + 1):
        r = requests.get(
            "https://api.ngnmarket.com/v1/companies",
            params={"page": page},
            headers={**UA, "Authorization": f"Bearer {api_key}"},
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        out.update(parse_ngnmarket_json(r.json()))
    return out


def fetch_prices(prefer_live=True):
    """Return ({ticker: quote}, source_used, trading_date_iso).

    Tries, in order: NGN Market live API (only if NGNMARKET_API_KEY is set and prefer_live),
    the NGX official end-of-day price list, then afx.kwayisi.org. Never raises: if every source
    fails it returns ({}, "unavailable", today)."""
    key = os.environ.get("NGNMARKET_API_KEY", "").strip()
    if prefer_live and key:
        try:
            data = fetch_ngnmarket(key)
            if data:
                return data, "NGN Market (live)", date.today().isoformat()
            print("NGN Market returned no companies; trying end-of-day prices.")
        except Exception as e:  # noqa: BLE001
            print(f"NGN Market failed ({e}); trying end-of-day prices.")
    try:
        data, asof = fetch_ngx_official()
        if data:
            return data, "NGX official (end of day)", asof or date.today().isoformat()
        print("NGX price list was empty; trying afx.kwayisi.org.")
    except Exception as e:  # noqa: BLE001
        print(f"NGX price list failed ({type(e).__name__}: {e}); trying afx.kwayisi.org.")
    try:
        data, asof = fetch_kwayisi()
        if data:
            return data, "afx.kwayisi.org (end of day)", asof or date.today().isoformat()
    except Exception as e:  # noqa: BLE001
        print(f"afx.kwayisi.org failed ({type(e).__name__}: {e}).")
    return {}, "unavailable", date.today().isoformat()


def usd_ngn_rate(fallback):
    try:
        r = requests.get("https://open.er-api.com/v6/latest/USD", headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        rate = r.json()["rates"]["NGN"]
        return float(rate), "open.er-api.com"
    except Exception as e:  # noqa: BLE001
        print(f"FX lookup failed ({e}); using fallback {fallback}")
        return float(fallback), "fallback in config.py"

