"""Watch for dividend announcements, dividend talk and new results; push them to your phone.

Run:  python dividend_watch.py             (news check; X too if it's an X hour and a token is set)
      python dividend_watch.py --x         (force an X check now, if X_BEARER_TOKEN is set)
      python dividend_watch.py --reminders (force today's qualification-date reminders)
      python dividend_watch.py --dry-run   (print, don't push or save)
"""
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import config
from ngx.data import load_dividends, load_watchlist
from ngx.dividends import (amount_in, classify, google_news_items, item_id, label,
                           match_companies, x_items)
from ngx.notify import push

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state" / "dividend_state.json"
DRY = "--dry-run" in sys.argv


def load_state():
    try:
        s = json.loads(STATE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        s = {}
    for k, v in {"seen": {}, "x_since": {}, "x_used": {}, "reminders": {}, "news": []}.items():
        s.setdefault(k, v)
    return s


def save_state(s):
    cutoff = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    s["seen"] = {k: v for k, v in s["seen"].items() if v >= cutoff}
    s["news"] = [n for n in s["news"] if (n.get("found") or "") >= cutoff][-300:]
    s["x_used"] = dict(sorted(s["x_used"].items())[-7:])
    s["reminders"] = {k: v for k, v in s["reminders"].items() if v >= cutoff[:10]}
    if DRY:
        return
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=1, sort_keys=True, default=str) + "\n")


def send(title, body, click=None, priority="default", tags="moneybag"):
    if DRY:
        print(f"[dry-run push] {title}\n{body}\n")
        return
    push(title, body, priority=priority, tags=tags, click=click)


def fmt_date(iso):
    if not iso:
        return "not announced"
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%a %d %b %Y")


def upcoming_rows(divs, ticker, today):
    return [r for r in divs.get(ticker, [])
            if (r["qualification_date"] and r["qualification_date"] >= today.isoformat())
            or (r["payment_date"] and r["payment_date"] >= today.isoformat())]


def run_news(watch, divs, state, use_x):
    items = google_news_items(watch, days=2)
    token = os.environ.get("X_BEARER_TOKEN", "").strip()
    if use_x and token:
        today = date.today().isoformat()
        budget = config.X_MAX_POSTS_PER_DAY - state["x_used"].get(today, 0)
        if budget > 0:
            xs, state["x_since"], used = x_items(watch, token, state["x_since"], budget)
            state["x_used"][today] = state["x_used"].get(today, 0) + used
            print(f"X: {len(xs)} posts (used {state['x_used'][today]}/{config.X_MAX_POSTS_PER_DAY} today)")
            items.extend(xs)
        else:
            print("X daily budget used up.")

    found, keys = [], set()
    for it in items:
        kind = classify(it["title"], it["link"])
        if it.get("channel") == "X" and kind and "ngxgroup.com" not in it["link"]:
            kind = "speculative" if kind != "results" else None  # social posts are never confirmation
        if kind is None or (kind == "results" and not config.RESULTS_ALERTS):
            continue
        for w in match_companies(it["title"], watch):
            amt = amount_in(it["title"])
            key = f"{w['ticker']}|{kind}|{amt}" if amt else f"{w['ticker']}|{kind}|{item_id(it['title'])}"
            if key in state["seen"] or key in keys:
                continue
            keys.add(key)
            found.append((kind, w, it, amt, key))

    # If a company has a confirmed dividend this run, don't also send a bare "results" alert.
    confirmed = {w["ticker"] for k, w, *_ in found if k == "confirmed"}
    found = [f for f in found if not (f[0] == "results" and f[1]["ticker"] in confirmed)]

    stamp = datetime.now(timezone.utc).isoformat(timespec="minutes")
    for kind, w, it, amt, key in found:
        state["seen"][key] = stamp
        when = it["published"].strftime("%d %b %H:%M UTC") if it.get("published") else ""
        lines = [it["title"], f"{it.get('source') or it.get('channel')}  {when}".strip(), ""]
        if kind == "confirmed":
            title = f"{label(kind)} dividend: {w['ticker']} {amt}".strip()
            lines.append("Reported as declared. Check the NGX filing for the final figures.")
            for r in upcoming_rows(divs, w["ticker"], date.today()):
                lines.append(f"On file: {r['type']} N{r['amount']:,.2f}, qualification "
                             f"{fmt_date(r['qualification_date'])}, payment {fmt_date(r['payment_date'])}")
            prio, tags = "high", "moneybag,white_check_mark"
        elif kind == "speculative":
            title = f"{label(kind)} dividend talk: {w['ticker']} {amt}".strip()
            lines.append("NOT confirmed by the company. Treat as a rumour until an NGX filing appears.")
            prio, tags = "default", "moneybag,grey_question"
        else:
            title = f"{label(kind)} out: {w['ticker']}"
            lines.append("No dividend mentioned in the headline yet. Watch for a dividend announcement.")
            prio, tags = "default", "page_facing_up"
        send(title, "\n".join(lines), click=it["link"], priority=prio, tags=tags)
        print("PUSH:", title)
        state["news"].append({
            "ticker": w["ticker"], "kind": kind, "title": it["title"], "link": it["link"],
            "source": it.get("source") or it.get("channel"), "channel": it.get("channel", "News"),
            "published": it["published"].isoformat() if it.get("published") else None,
            "amount": amt, "found": stamp,
        })
    if not found:
        print("No new dividend or results news.")


def run_reminders(watch, divs, state):
    today = date.today()
    names = {w["ticker"]: w for w in watch}
    sent = 0
    for t, rows in divs.items():
        if t not in names:
            continue
        for r in rows:
            if not r["qualification_date"] or r["amount"] is None:
                continue
            q = date.fromisoformat(r["qualification_date"])
            days = (q - today).days
            if days not in config.QUALIFICATION_REMINDER_DAYS:
                continue
            key = f"{t}|{r['qualification_date']}|{days}"
            if key in state["reminders"]:
                continue
            body = (f"{names[t]['name']}: {r['type']} dividend N{r['amount']:,.2f}\n"
                    f"Qualification date: {fmt_date(r['qualification_date'])}\n"
                    f"Register closes: {fmt_date(r['closure_date'])}\n"
                    f"Payment: {fmt_date(r['payment_date'])}\n\n"
                    "You must be on the register by the qualification date. "
                    "Check the last day to buy with your broker.")
            send(f"{t} dividend qualifies in {days} day{'s' if days != 1 else ''}", body,
                 priority="default", tags="calendar,moneybag")
            state["reminders"][key] = today.isoformat()
            sent += 1
    print(f"Reminders sent: {sent}")


def main():
    watch = load_watchlist()
    divs = load_dividends()
    state = load_state()
    hour = datetime.now(timezone.utc).hour
    run_news(watch, divs, state, use_x=("--x" in sys.argv or hour in config.X_CHECK_HOURS_UTC))
    if "--reminders" in sys.argv or hour == 7:
        run_reminders(watch, divs, state)
    save_state(state)


if __name__ == "__main__":
    main()
