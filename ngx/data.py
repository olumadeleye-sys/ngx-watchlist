"""Load the watchlist and EPS history from the CSV files in data/."""
import csv
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def load_watchlist():
    with open(DATA / "watchlist.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["ticker"] = r["ticker"].strip().upper()
        r["news_terms"] = [t.strip() for t in r["news_terms"].split("|") if t.strip()]
    return rows


def load_eps():
    """Return {ticker: {"annual": [(period, period_end, eps, ccy), ...] oldest->newest, "ttm": (...) or None}}"""
    out = defaultdict(lambda: {"annual": [], "ttm": None})
    with open(DATA / "eps.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not r["eps"].strip():
                continue
            item = (r["period"], r["period_end"], float(r["eps"]), r["currency"].strip().upper())
            if r["period"].upper() == "TTM":
                out[r["ticker"].upper()]["ttm"] = item
            else:
                out[r["ticker"].upper()]["annual"].append(item)
    for v in out.values():
        v["annual"].sort(key=lambda x: x[1])
    return out


def load_dividends():
    """Return {ticker: [row, ...]} newest first. Dates are ISO strings ('' if unknown)."""
    out = defaultdict(list)
    with open(DATA / "dividends.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            r["ticker"] = r["ticker"].strip().upper()
            r["amount"] = float(r["amount"]) if r["amount"].strip() else None
            out[r["ticker"]].append(r)
    for rows in out.values():
        rows.sort(key=lambda r: r["payment_date"] or r["qualification_date"] or "", reverse=True)
    return out


def load_quarterly():
    """Return {ticker: [row, ...]} oldest period first. EPS values are year-to-date (cumulative)."""
    out = defaultdict(list)
    with open(DATA / "eps_quarterly.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            r["ticker"] = r["ticker"].strip().upper()
            r["eps_ytd"] = float(r["eps_ytd"])
            r["eps_prior_ytd"] = float(r["eps_prior_ytd"]) if r["eps_prior_ytd"].strip() else None
            r["currency"] = r["currency"].strip().upper()
            r["use_for_ttm"] = r["use_for_ttm"].strip().lower() == "yes"
            out[r["ticker"]].append(r)
    for rows in out.values():
        rows.sort(key=lambda r: r["period_end"])
    return out
