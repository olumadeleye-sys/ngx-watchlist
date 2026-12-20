"""Check the watchlist for big daily drops and push an alert to your phone.

Run:  python check_prices.py            (normal check)
      python check_prices.py --test     (send a test notification)
      python check_prices.py --eod      (force end-of-day prices, ignore the live API)
      python check_prices.py --live-only (do nothing unless NGNMARKET_API_KEY is set)
"""
import json
import os
import sys
from pathlib import Path

import config
from ngx.data import load_watchlist
from ngx.news import company_news
from ngx.notify import push
from ngx.prices import fetch_prices

STATE = Path(__file__).resolve().parent / "state" / "alerts.json"
REALERT_STEP = 3.0  # alert again the same day if it falls a further 3 points


def report_url():
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{name}/"
    return None


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    # keep the last 30 trading days only
    keep = dict(sorted(state.items())[-30:])
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(keep, indent=2, sort_keys=True) + "\n")


def fmt_naira(x):
    return f"N{x:,.2f}"


def main():
    if "--test" in sys.argv:
        ok = push("NGX watchlist: test alert", "If you can read this, phone alerts are working.",
                  priority="default", tags="white_check_mark", click=report_url())
        print("Test sent." if ok else "Test not sent (NTFY_TOPIC missing).")
        return

    if "--live-only" in sys.argv and not os.environ.get("NGNMARKET_API_KEY", "").strip():
        print("No NGNMARKET_API_KEY set - skipping the intraday check (end-of-day check still runs).")
        return

    watch = load_watchlist()
    prices, source, trade_date = fetch_prices(prefer_live="--eod" not in sys.argv)
    print(f"Prices from {source} for {trade_date}: {len(prices)} stocks")
    if not prices:
        print("No price source could be reached - skipping the drop check this time.")
        return

    state = load_state()
    today = state.setdefault(trade_date, {})
    alerts = []
    missing = []
    for w in watch:
        q = prices.get(w["ticker"])
        if not q or q["pct"] is None:
            missing.append(w["ticker"])
            continue
        pct = q["pct"]
        if pct > config.DROP_THRESHOLD_PCT:
            continue
        last = today.get(w["ticker"])
        if last is not None and pct > last - REALERT_STEP:
            continue  # already alerted at a similar level today
        alerts.append((w, q))
        today[w["ticker"]] = round(pct, 2)

    if missing:
        print("No price found for:", ", ".join(missing))

    for w, q in alerts:
        news = company_news(w["news_terms"], days=config.NEWS_LOOKBACK_DAYS,
                            limit=config.HEADLINES_PER_ALERT)
        lines = [
            f"{w['name']} ({w['sector']})",
            f"Price {fmt_naira(q['price'])}  {q['pct']:+.2f}% today",
            f"Source: {source}",
        ]
        if news:
            lines.append("")
            lines.append("Recent news:")
            for n in news:
                mark = "! " if n["flag"] else "- "
                src = f" ({n['source']})" if n["source"] else ""
                lines.append(f"{mark}{n['title']}{src}")
        else:
            lines.append("No company news found in the last week.")
        title = f"{w['ticker']} down {abs(q['pct']):.1f}% today"
        push(title, "\n".join(lines), priority="high", click=report_url())
        print("ALERT:", title)

    if not alerts:
        print(f"No new drops of {config.DROP_THRESHOLD_PCT}% or more.")
    save_state(state)


if __name__ == "__main__":
    main()
