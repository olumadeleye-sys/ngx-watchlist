"""Share price just before each stock's latest dividend.

"Price before dividend" = the closing price on the last trading day before the qualification date
(the last day the shares were still on the register with the dividend attached). Prices come from the
NGX's own daily "Shares Outstanding" PDF, which lists every stock's closing price for that day.
Results are saved in data/dividend_prices.csv so each date is only looked up once.
"""
import csv
import io
import re
from datetime import date, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "data" / "dividend_prices.csv"
UA = {"User-Agent": "ngx-watchlist/1.0 (personal dividend tracker)"}
PDF_URL = "https://doclib.ngxgroup.com/DownloadsContent/SHARES%20OUTSTANDING%20FOR%20{d}.pdf"
FIELDS = ["ticker", "qualification_date", "price_date", "close", "source"]
NUM = re.compile(r"-?\d[\d,]*\.?\d*")


def load():
    out = {}
    try:
        with open(FILE, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                out[(r["ticker"].upper(), r["qualification_date"])] = {
                    "price_date": r["price_date"], "close": float(r["close"]), "source": r["source"]}
    except FileNotFoundError:
        pass
    return out


def save_row(row):
    new_file = not FILE.exists()
    with open(FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            w.writeheader()
        w.writerow(row)


def parse_close(pdf_text, ticker):
    """Lines look like: 'MTNN MTN NIGERIA COMMUNICATIONS PLC 0.02 264.00 20,995,560,103 5,542,827,867,192.00'
    -> nominal value, closing price, shares outstanding, market cap. Closing price is the third number from the end."""
    for line in pdf_text.splitlines():
        parts = line.split()
        if not parts or parts[0].upper() != ticker.upper():
            continue
        nums = [n for n in NUM.findall(" ".join(parts[1:])) if any(c.isdigit() for c in n)]
        if len(nums) >= 3:
            try:
                return float(nums[-3].replace(",", ""))
            except ValueError:
                continue
    return None


def fetch_pdf_text(day):
    from pypdf import PdfReader  # imported here so the rest of the tool works without it
    r = requests.get(PDF_URL.format(d=day.strftime("%d-%m-%Y")), headers=UA, timeout=30)
    if r.status_code != 200 or not r.content.startswith(b"%PDF"):
        return None
    reader = PdfReader(io.BytesIO(r.content))
    return "\n".join((p.extract_text() or "") for p in reader.pages)


def latest_cash_dividends(divs, today=None):
    """{ticker: row} for each stock's most recent cash dividend whose qualification date has passed."""
    today = (today or date.today()).isoformat()
    out = {}
    for t, rows in divs.items():
        for r in rows:  # rows are newest first
            if r["amount"] and r["qualification_date"] and r["qualification_date"] <= today:
                out[t] = r
                break
    return out


def update(divs, log=print, max_lookups=40):
    """Look up the pre-dividend price for any latest dividend not yet in data/dividend_prices.csv."""
    have = load()
    cache = {}
    added = 0
    for t, r in latest_cash_dividends(divs).items():
        q = r["qualification_date"]
        if (t, q) in have or added >= max_lookups:
            continue
        qd = date.fromisoformat(q)
        for back in range(1, 8):  # last trading day before qualification (skips weekends/holidays)
            day = qd - timedelta(days=back)
            if day.weekday() >= 5:
                continue
            try:
                if day not in cache:
                    cache[day] = fetch_pdf_text(day)
                text = cache[day]
            except Exception as e:  # noqa: BLE001
                log(f"NGX daily list for {day} failed: {e}")
                text = None
            if not text:
                continue
            close = parse_close(text, t)
            if close:
                row = {"ticker": t, "qualification_date": q, "price_date": day.isoformat(),
                       "close": f"{close:.2f}", "source": "NGX daily list"}
                save_row(row)
                have[(t, q)] = {"price_date": row["price_date"], "close": close, "source": row["source"]}
                added += 1
                log(f"Pre-dividend price for {t}: N{close:,.2f} on {day}")
            break
    return have
