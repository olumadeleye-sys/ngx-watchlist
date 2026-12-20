"""Share-price performance: 1M, 3M, 6M, 1Y (52-week) and 3Y change, plus the 52-week high and low.

Sources, best first:
  1. iTick weekly price bars (needs the free ITICK_TOKEN secret): everything, including 52-week high/low.
  2. Our own daily price log (data/price_history.csv), once it is long enough.
  3. afx.kwayisi.org stock pages: 1M (4WK), 3M, 6M, 1Y, YTD - no sign-up needed.
  4. 29 Dec 2023 NGX closing prices (data/price_anchors.csv) for the 3-year change.
"""
import csv
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "data" / "price_history.csv"
ANCHORS = ROOT / "data" / "price_anchors.csv"
UA = {"User-Agent": "ngx-watchlist/1.0 (personal price tracker)"}

PERIODS = ["1M", "3M", "6M", "1Y", "3Y"]
KWAYISI_LABELS = {"1WK": "1W", "4WK": "1M", "3MO": "3M", "6MO": "6M", "1YR": "1Y", "YTD": "YTD"}
DAYS = {"1M": 30, "3M": 91, "6M": 182, "1Y": 365, "3Y": 1095}


def _pct(text):
    t = (text or "").replace("%", "").replace(",", "").replace("\u2212", "-").strip()
    if t in ("", "-", "—"):
        return 0.0  # the site leaves the cell empty when the price hasn't moved
    try:
        return float(t)
    except ValueError:
        return None


# ------------------------------------------------------------------ kwayisi
def parse_kwayisi_perf(html):
    """Performance tables are header rows (1WK 4WK 3MO / 6MO 1YR YTD) each followed by a row of values."""
    soup = BeautifulSoup(html, "html.parser")
    out = {}
    rows = soup.find_all("tr")
    for i, tr in enumerate(rows):
        heads = [c.get_text(strip=True).upper() for c in tr.find_all(["th", "td"])]
        if heads and all(h in KWAYISI_LABELS for h in heads) and i + 1 < len(rows):
            vals = [c.get_text(strip=True) for c in rows[i + 1].find_all(["td", "th"])]
            for h, v in zip(heads, vals):
                p = _pct(v)
                if p is not None:
                    out[KWAYISI_LABELS[h]] = p
    return out


def fetch_kwayisi_perf(ticker):
    r = requests.get(f"https://afx.kwayisi.org/ngx/{ticker.lower()}.html", headers=UA, timeout=15)
    r.raise_for_status()
    return parse_kwayisi_perf(r.text)


# ------------------------------------------------------------------ iTick
def fetch_itick_weekly(ticker, token, bars=170):
    r = requests.get("https://api.itick.org/stock/kline",
                     params={"region": "NG", "code": ticker.upper(), "kType": 9, "limit": bars},
                     headers={**UA, "accept": "application/json", "token": token}, timeout=30)
    r.raise_for_status()
    js = r.json()
    if js.get("code") not in (0, "0", None):
        raise RuntimeError(js.get("msg") or f"iTick error {js.get('code')}")
    data = js.get("data") or []
    out = []
    for b in data:
        try:
            out.append({"date": datetime.fromtimestamp(int(b["t"]) / 1000, tz=timezone.utc).date(),
                        "h": float(b["h"]), "l": float(b["l"]), "c": float(b["c"])})
        except (KeyError, TypeError, ValueError):
            continue
    out.sort(key=lambda x: x["date"])
    return out


def perf_from_bars(bars, price, today=None):
    """bars: [{date, h, l, c}] oldest first (any frequency)."""
    today = today or date.today()
    out = {}
    if not bars or not price:
        return out
    first = bars[0]["date"]
    for p, days in DAYS.items():
        target = today - timedelta(days=days)
        if first > target + timedelta(days=10):
            continue  # not enough history for this period
        past = [b for b in bars if b["date"] <= target]
        ref = (past[-1] if past else bars[0])["c"]
        if ref:
            out[p] = (price / ref - 1) * 100
    year = [b for b in bars if b["date"] > today - timedelta(days=365)]
    if year and first <= today - timedelta(days=355):
        out["high52"] = max(max(b["h"] for b in year), price)
        out["low52"] = min(min(b["l"] for b in year), price)
    return out


# ------------------------------------------------------------------ own history
def load_history():
    hist = {}
    try:
        with open(HISTORY, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                c = float(r["close"])
                d = date.fromisoformat(r["date"])
                hist.setdefault(r["ticker"], []).append({"date": d, "h": c, "l": c, "c": c})
    except FileNotFoundError:
        pass
    for v in hist.values():
        v.sort(key=lambda x: x["date"])
    return hist


def append_history(prices, trade_date, tickers):
    """Log today's closing prices so the tool builds its own history over time."""
    existing = set()
    if HISTORY.exists():
        with open(HISTORY, newline="", encoding="utf-8") as f:
            existing = {(r["date"], r["ticker"]) for r in csv.DictReader(f)}
    new = [(trade_date, t, prices[t]["price"]) for t in tickers
           if t in prices and prices[t].get("price") and (trade_date, t) not in existing]
    if not new:
        return 0
    write_header = not HISTORY.exists()
    with open(HISTORY, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if write_header:
            w.writerow(["date", "ticker", "close"])
        w.writerows(new)
    return len(new)


# ------------------------------------------------------------------ anchors
def load_anchors():
    out = {}
    with open(ANCHORS, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            has_price = bool(r["close"].strip())
            out[r["ticker"]] = {"date": date.fromisoformat(r["date"]) if has_price else None,
                                "close": float(r["close"]) if has_price else None,
                                "factor": float(r["adjust_factor"] or 1), "note": r["note"]}
    return out


def perf_from_anchor(anchor, price, today=None):
    today = today or date.today()
    if not anchor or not price or not anchor["close"]:
        return None, None
    years = (today - anchor["date"]).days / 365.25
    change = (price * anchor["factor"] / anchor["close"] - 1) * 100
    label = "3Y" if 2.9 <= years <= 3.1 else f"Since {anchor['date'].strftime('%b %Y')}"
    return change, label


# ------------------------------------------------------------------ combine
def build_performance(watch, prices, use_network=True, log=print):
    """Return {ticker: {"1M":..,"3M":..,"6M":..,"1Y":..,"3Y":..,"3Y_label":..,"high52":..,"low52":..,"source":..}}."""
    token = os.environ.get("ITICK_TOKEN", "").strip()
    hist = load_history()
    anchors = load_anchors()
    import config  # local import so this module works without config in tests
    out = {}
    kwayisi_ok = True  # stop trying a site after its first connection failure
    itick_ok = True
    for i, w in enumerate(watch):
        t = w["ticker"]
        price = (prices.get(t) or {}).get("price")
        perf, sources = {}, []
        if use_network and token and itick_ok:
            try:
                if i:
                    time.sleep(config.ITICK_SECONDS_BETWEEN_CALLS)
                p = perf_from_bars(fetch_itick_weekly(t, token), price)
                if p:
                    perf.update(p)
                    sources.append("iTick")
            except requests.exceptions.ConnectionError as e:
                log(f"iTick unreachable ({e}); skipping it for this run")
                itick_ok = False
            except Exception as e:  # noqa: BLE001
                log(f"iTick failed for {t}: {e}")
        if t in hist:
            for k, v in perf_from_bars(hist[t], price).items():
                perf.setdefault(k, v)
        if use_network and kwayisi_ok and any(k not in perf for k in ("1M", "3M", "6M", "1Y")):
            try:
                kp = fetch_kwayisi_perf(t)
                for k, v in kp.items():
                    perf.setdefault(k, v)
                if kp:
                    sources.append("afx.kwayisi.org")
                time.sleep(0.5)
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                log(f"afx.kwayisi.org unreachable ({type(e).__name__}); skipping it for this run")
                kwayisi_ok = False
            except Exception as e:  # noqa: BLE001
                log(f"kwayisi performance failed for {t}: {e}")
        if "3Y" not in perf and anchors.get(t) and not anchors[t]["close"] and anchors[t]["note"]:
            perf["note"] = anchors[t]["note"]
        if "3Y" not in perf:
            ch, label = perf_from_anchor(anchors.get(t), price)
            if ch is not None:
                perf["3Y"] = ch
                perf["3Y_label"] = label
                sources.append("NGX 29 Dec 2023 close")
                if anchors[t]["note"]:
                    perf["note"] = anchors[t]["note"]
        perf["source"] = ", ".join(sources)
        out[t] = perf
    return out
