"""Build docs/index.html: the watchlist by sector, 3-year EPS vs share price, and recent news.

Run:  python build_report.py
      python build_report.py --no-news           (skip news lookups)
      python build_report.py --prices-json f.json (use saved prices, for testing)
"""
import html
import json
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import config
from ngx.data import load_dividends, load_eps, load_quarterly, load_watchlist
from ngx.news import company_news
from ngx import dividend_prices
from ngx.performance import append_history, build_performance
from ngx.prices import fetch_prices, usd_ngn_rate

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "docs" / "index.html"
STATE = ROOT / "state" / "alerts.json"
DIV_STATE = ROOT / "state" / "dividend_state.json"
PERF_STATE = ROOT / "state" / "performance.json"
TODAY = date.today()
FX_FOR_CARDS = config.FALLBACK_USD_NGN  # replaced with the live rate in main()
PRE_DIV = {}  # {(ticker, qualification_date): {...}} filled in main()

SECTOR_ORDER = ["Financial Services", "Oil & Gas", "ICT & Telecoms", "Industrial Goods",
                "Consumer Goods", "Utilities & Power", "Agriculture"]


def esc(x):
    return html.escape(str(x), quote=True)


def to_ngn(eps, ccy, fx):
    return eps * fx if ccy == "USD" else eps


def eps_trend(vals):
    """vals: list of NGN EPS oldest->newest (3 years)."""
    if len(vals) < 2:
        return "Not enough history"
    first, last = vals[0], vals[-1]
    years = len(vals) - 1
    if first > 0 and last > 0:
        cagr = (last / first) ** (1 / years) - 1
        return f"{cagr * 100:+.0f}% a year"
    if first <= 0 < last:
        return "Back to profit"
    if first > 0 >= last:
        return "Loss in latest year"
    return "Loss-making"


def ttm_from_quarterly(e, qrows):
    """Trailing-12-month EPS = latest full year - same period last year + year-to-date this year."""
    if not qrows or not e["annual"]:
        return None
    latest = qrows[-1]
    fy = e["annual"][-1]  # (period, period_end, eps, ccy)
    if not latest["use_for_ttm"] or latest["eps_prior_ytd"] is None or fy[3] != latest["currency"]:
        return None
    fy_end = date.fromisoformat(fy[1])
    q_end = date.fromisoformat(latest["period_end"])
    if not (timedelta(days=0) < q_end - fy_end <= timedelta(days=366)):
        return None
    eps = fy[2] - latest["eps_prior_ytd"] + latest["eps_ytd"]
    return ("TTM", latest["period_end"], round(eps, 4), latest["currency"])


def analyse(watch, prices, eps, fx, quarterly=None):
    quarterly = quarterly or {}
    rows = []
    for w in watch:
        t = w["ticker"]
        q = prices.get(t) or {}
        e = eps.get(t, {"annual": [], "ttm": None})
        annual = e["annual"][-3:]
        annual_ngn = [(p, to_ngn(v, c, fx), c) for p, _, v, c in annual]
        qrows = quarterly.get(t, [])
        basis = ttm_from_quarterly(e, qrows) or e["ttm"] or (e["annual"][-1] if e["annual"] else None)
        pe = None
        basis_label = ""
        if basis and q.get("price"):
            basis_eps = to_ngn(basis[2], basis[3], fx)
            basis_label = (f"TTM to {datetime.strptime(basis[1], '%Y-%m-%d').strftime('%b %y')}"
                           if basis[0].upper() == "TTM" else basis[0])
            pe = q["price"] / basis_eps if basis_eps > 0 else None
        rows.append({
            **w,
            "price": q.get("price"),
            "pct": q.get("pct"),
            "annual": annual_ngn,
            "trend": eps_trend([v for _, v, _ in annual_ngn]),
            "pe": pe,
            "basis_label": basis_label,
            "loss": bool(basis) and to_ngn(basis[2], basis[3], fx) <= 0,
            "usd": any(c == "USD" for _, _, c in annual_ngn),
            "quarterly": qrows,
        })
    by_sector = {}
    for r in rows:
        by_sector.setdefault(r["sector"], []).append(r)
    for sector, items in by_sector.items():
        pes = [r["pe"] for r in items if r["pe"]]
        med = statistics.median(pes) if pes else None
        for r in items:
            r["sector_pe"] = med
            if r["pe"] is None:
                r["verdict"] = ("Loss-making", "loss") if r["loss"] else ("No P/E", "na")
            elif med and r["pe"] < med * config.CHEAP_VS_SECTOR:
                r["verdict"] = ("Cheap vs sector", "cheap")
            elif med and r["pe"] > med * config.EXPENSIVE_VS_SECTOR:
                r["verdict"] = ("Expensive vs sector", "dear")
            else:
                r["verdict"] = ("In line with sector", "inline")
        items.sort(key=lambda r: (r["pe"] is None, r["pe"] or 0))
    return by_sector


def spark(annual):
    """Tiny SVG bar chart of EPS by year. Blue = profit, red = loss. Hover shows the value."""
    if not annual:
        return ""
    w, h, gap = 84, 34, 6
    bw = (w - gap * (len(annual) - 1)) / len(annual)
    vals = [v for _, v, _ in annual]
    top, bot = max(max(vals), 0), min(min(vals), 0)
    span = (top - bot) or 1
    mid = 2 + (h - 4) * top / span  # zero line: bottom if all profits, top if all losses
    parts = [f'<svg class="spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
             f'aria-label="EPS by year">',
             f'<line x1="0" x2="{w}" y1="{mid}" y2="{mid}" class="base"/>']
    for i, (p, v, _) in enumerate(annual):
        bh = max(abs(v) / span * (h - 4), 1.5)
        x = i * (bw + gap)
        y = mid - bh if v >= 0 else mid
        cls = "pos" if v >= 0 else "neg"
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bh:.1f}" rx="2" '
                     f'class="{cls}"><title>{esc(p)}: N{v:,.2f}</title></rect>')
    parts.append("</svg>")
    return "".join(parts)


def fmt(x, nd=2):
    return "—" if x is None else f"{x:,.{nd}f}"


def quarterly_block(qrows, fx):
    if not qrows:
        return '<div class="qbox muted small">No 2026 quarterly EPS on file.</div>'
    cells = []
    for r in qrows:
        v = to_ngn(r["eps_ytd"], r["currency"], fx)
        cells.append(f'<div><span class="lbl">{esc(r["period"])}</span>'
                     f'<span class="{"negv" if v < 0 else ""}">{fmt(v)}</span></div>')
    last = qrows[-1]
    yoy = ""
    if last["eps_prior_ytd"] is not None:
        cur, prev = last["eps_ytd"], last["eps_prior_ytd"]
        if prev > 0:
            ch = (cur - prev) / prev * 100
            cls = "up" if ch >= 0 else "down"
            yoy = f'<span class="{cls}">{ch:+.0f}%</span> vs same period 2025 ({fmt(to_ngn(prev, last["currency"], fx))})'
        elif prev <= 0 < cur:
            yoy = f'<span class="up">back to profit</span> vs same period 2025 ({fmt(to_ngn(prev, last["currency"], fx))})'
        else:
            yoy = f'vs same period 2025: {fmt(to_ngn(prev, last["currency"], fx))}'
    note = f'<div class="note">{esc(last["note"])}</div>' if last.get("note") else ""
    usd = '<div class="note">Reported in US$, converted at today’s rate.</div>' if last["currency"] == "USD" else ""
    return (f'<div class="qbox"><div class="divhead"><b>2026 EPS so far</b> '
            f'<span class="muted small">year to date</span></div>'
            f'<div class="eps qeps">{"".join(cells)}</div>'
            f'<div class="small" style="margin-top:4px">{yoy}</div>{note}{usd}</div>')


def perf_chart(perf):
    """Horizontal bar chart of 1M, 3M, 6M, 1Y and 3Y price change. Blue = up, red = down."""
    rows = []
    for k in ["1M", "3M", "6M", "1Y", "3Y"]:
        if perf.get(k) is not None:
            label = perf.get("3Y_label", "3Y") if k == "3Y" else k
            rows.append((k, label, perf[k]))
    if not rows:
        return ""
    W, row_h, lab_w, val_w = 300, 20, 78, 56
    area = W - lab_w - val_w - 6
    vmax = max(max(v for *_, v in rows), 0)
    vmin = min(min(v for *_, v in rows), 0)
    span = (vmax - vmin) or 1
    zero = lab_w + area * (-vmin / span)
    H = row_h * len(rows) + 4
    out = [f'<svg class="perf" viewBox="0 0 {W} {H}" width="100%" role="img" '
           f'aria-label="Share price change by period">',
           f'<line x1="{zero:.1f}" x2="{zero:.1f}" y1="0" y2="{H}" class="base"/>']
    for i, (k, label, v) in enumerate(rows):
        y = 2 + i * row_h
        bw = max(abs(v) / span * area, 2)
        x = zero if v >= 0 else zero - bw
        cls = "pos" if v >= 0 else "neg"
        vcls = "pval up" if v >= 0 else "pval down"
        out.append(f'<text x="0" y="{y + 13}" class="plab">{esc(label)}</text>')
        out.append(f'<rect x="{x:.1f}" y="{y + 3}" width="{bw:.1f}" height="12" rx="3" class="{cls}">'
                   f'<title>{esc(label)}: {v:+.1f}%</title></rect>')
        out.append(f'<text x="{W}" y="{y + 13}" text-anchor="end" class="{vcls}">{v:+.1f}%</text>')
    out.append("</svg>")
    return "".join(out)


def week52_line(perf, price):
    bits = []
    if perf.get("1Y") is not None:
        cls = "up" if perf["1Y"] >= 0 else "down"
        bits.append(f'<b>52-week change:</b> <span class="{cls}">{perf["1Y"]:+.1f}%</span>')
    hi, lo = perf.get("high52"), perf.get("low52")
    rng = ""
    if hi and lo and price and hi > lo:
        below = (price / hi - 1) * 100
        above = (price / lo - 1) * 100
        pos = min(max((price - lo) / (hi - lo), 0), 1) * 100
        bits.append(f'<span class="muted">{below:.0f}% from 52-wk high · {above:+.0f}% from low</span>')
        rng = (f'<div class="rng"><span class="small">N{fmt(lo)}</span><div class="rbar">'
               f'<i style="left:{pos:.0f}%"></i></div><span class="small">N{fmt(hi)}</span></div>')
    if perf.get("YTD") is not None:
        bits.append(f'<span class="muted">YTD {perf["YTD"]:+.1f}%</span>')
    return f'<div class="small w52">{" · ".join(bits)}</div>{rng}' if bits else ""


def perf_block(perf, price):
    if not perf or not any(perf.get(k) is not None for k in ["1M", "3M", "6M", "1Y", "3Y"]):
        note = perf.get("note") if perf else ""
        return f'<div class="qbox muted small">Price-change data not available yet.{" " + esc(note) if note else ""}</div>'
    note = f'<div class="note">{esc(perf["note"])}</div>' if perf.get("note") else ""
    src = f'<div class="note">Source: {esc(perf["source"])}</div>' if perf.get("source") else ""
    return (f'<div class="qbox"><div class="divhead"><b>Share price change</b></div>'
            f'{perf_chart(perf)}{week52_line(perf, price)}{note}{src}</div>')


def short_date(iso):
    if not iso:
        return "—"
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%d %b %Y")


def dividend_stats(rows, price):
    """Total cash dividends paid in the last 12 months and the yield on today's price."""
    start = (TODAY - timedelta(days=365)).isoformat()
    paid = [d for d in rows if d["amount"] and d["payment_date"]
            and start <= d["payment_date"] <= TODAY.isoformat()]
    total = sum(d["amount"] for d in paid)
    yld = (total / price * 100) if (price and total) else None
    return total, yld


def pre_dividend_line(rows, price, pre):
    """Price on the last trading day before the latest dividend's qualification date, and change since."""
    if not pre:
        return ""
    latest = next((d for d in rows if d["amount"] and d["qualification_date"]
                   and d["qualification_date"] <= TODAY.isoformat()), None)
    if not latest:
        return ""
    hit = pre.get((latest["ticker"], latest["qualification_date"]))
    if not hit:
        return ""
    before = hit["close"]
    pday = datetime.strptime(hit["price_date"], "%Y-%m-%d").strftime("%a %d %b %Y")
    share = latest["amount"] / before * 100 if before else None
    since = ""
    if price and before:
        ch = (price / before - 1) * 100
        cls = "up" if ch >= 0 else "down"
        since = f' · now N{fmt(price)} (<span class="{cls}">{ch:+.1f}%</span>)'
    return (f'<div class="small prediv"><b>Price before last dividend:</b> N{fmt(before)} on {pday} '
            f'<span class="muted">(last trading day before qualification)</span>'
            f'{f" · dividend was {share:.1f}% of that price" if share else ""}{since}</div>')


def dividend_block(rows, price, news_items, pre=None):
    total, yld = dividend_stats(rows, price)
    head = (f'<div class="divhead"><b>Dividends</b> <span class="muted small">last 12 months: '
            f'{"N" + format(total, ",.2f") if total else "none paid"}'
            f'{f" · yield {yld:.1f}%" if yld else ""}</span></div>')
    lines = []
    for d in rows[:3]:
        upcoming = (d["payment_date"] or "") >= TODAY.isoformat() or (d["qualification_date"] or "") >= TODAY.isoformat()
        amt = f'N{d["amount"]:,.2f}' if d["amount"] is not None else ""
        status = '<span class="pill upcoming">Upcoming</span>' if upcoming else ""
        closure = f' · register closes {short_date(d["closure_date"])}' if d["closure_date"] else ""
        note = f'<div class="muted small">{esc(d["note"])}</div>' if d.get("note") else ""
        lines.append(f'<li><b>{esc(d["type"])} {amt}</b> {status}<br><span class="small">'
                     f'{"Qualified " + short_date(d["qualification_date"]) + closure + " · " if d["qualification_date"] else ""}'
                     f'{"payable" if upcoming else "paid"} {short_date(d["payment_date"])}</span>{note}</li>')
    body = f'<ul class="divs">{"".join(lines)}</ul>' if lines else '<div class="muted small">No dividend on file for 2025–2026.</div>'
    tags = ""
    if news_items:
        lis = []
        for n in news_items[:4]:
            cls = n["kind"]
            lis.append(f'<li><span class="tag {cls}">{esc(n["kind"].upper())}</span> '
                       f'<a href="{esc(n["link"])}" target="_blank" rel="noopener">{esc(n["title"][:160])}</a> '
                       f'<span class="muted">{esc(n.get("source") or "")}</span></li>')
        tags = f'<ul class="news divnews">{"".join(lis)}</ul>'
    return f'<div class="divbox">{head}{pre_dividend_line(rows, price, pre)}{body}{tags}</div>'


def card(r, news, divs=None, div_news=None, perf=None):
    pct = r["pct"]
    pct_cls = "down" if (pct or 0) < 0 else "up"
    big_drop = pct is not None and pct <= config.DROP_THRESHOLD_PCT
    eps_cells = "".join(
        f'<div><span class="lbl">{esc(p)}</span><span class="{"negv" if v < 0 else ""}">'
        f'{fmt(v)}</span></div>' for p, v, _ in r["annual"]) or '<div class="muted">No EPS on file</div>'
    usd_note = '<div class="note">Reports EPS in US$, converted at today’s rate.</div>' if r["usd"] else ""
    news_html = ""
    if news:
        lis = []
        for n in news:
            when = n["published"].strftime("%d %b") if n["published"] else ""
            flag = '<span class="flag" title="Possibly price-moving">●</span> ' if n["flag"] else ""
            lis.append(f'<li>{flag}<a href="{esc(n["link"])}" target="_blank" rel="noopener">'
                       f'{esc(n["title"])}</a> <span class="muted">{esc(n["source"])} {when}</span></li>')
        news_html = f'<ul class="news">{"".join(lis)}</ul>'
    elif news is not None:
        news_html = '<div class="muted small">No news in the last week.</div>'
    return f"""
<article class="card{' alert' if big_drop else ''}">
  <header>
    <div><b>{esc(r['ticker'])}</b> <span class="muted">{esc(r['name'])}</span></div>
    <div class="px">N{fmt(r['price'])} <span class="{pct_cls}">{'' if pct is None else f'{pct:+.2f}%'}</span></div>
  </header>
  <div class="row">
    <div class="eps">{eps_cells}</div>
    {spark(r['annual'])}
  </div>
  <div class="row metrics">
    <div><span class="lbl">EPS trend</span>{esc(r['trend'])}</div>
    <div><span class="lbl">P/E ({esc(r['basis_label'] or '—')})</span>{fmt(r['pe'], 1)}</div>
    <div><span class="lbl">Sector P/E</span>{fmt(r['sector_pe'], 1)}</div>
    <div><span class="pill {r['verdict'][1]}">{esc(r['verdict'][0])}</span></div>
  </div>
  {usd_note}
  {perf_block(perf or {}, r['price'])}
  {quarterly_block(r.get('quarterly') or [], FX_FOR_CARDS)}
  {dividend_block(divs or [], r['price'], div_news or [], PRE_DIV)}
  {news_html}
</article>"""


CSS = """
:root{--bg:#f9f9f9;--card:#fff;--ink:#191919;--ink2:#666;--line:#e7e7e7;--base:#c2c2c2;
--pos:#257de0;--neg:#dc3c3d;--good:#006c10;--alert:#fdecec}
@media (prefers-color-scheme:dark){:root{--bg:#0b0b0b;--card:#191919;--ink:#efefef;--ink2:#9c9c9c;
--line:#303030;--base:#474747;--pos:#338ced;--neg:#eb6263;--good:#53c556;--alert:#3a1f1f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:760px;margin:0 auto;padding:16px}
h1{font-size:22px;margin:4px 0}h2{scroll-margin-top:52px}h2{font-size:17px;margin:24px 0 8px;padding-top:8px;border-top:1px solid var(--line)}
.muted{color:var(--ink2)}.small{font-size:13px}.note{font-size:12px;color:var(--ink2);margin-top:6px}
nav{display:flex;gap:6px;overflow-x:auto;padding:8px 0;position:sticky;top:0;background:var(--bg)}
nav a{white-space:nowrap;font-size:13px;padding:4px 10px;border:1px solid var(--line);border-radius:14px;
color:var(--ink);text-decoration:none;background:var(--card)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px;margin:8px 0}
.card.alert{background:var(--alert);border-color:var(--neg)}
.card header{display:flex;justify-content:space-between;gap:8px;align-items:baseline}
.px{white-space:nowrap;font-variant-numeric:tabular-nums}
.up{color:var(--good)}.down{color:var(--neg)}
.row{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-top:8px;flex-wrap:wrap}
.eps{display:flex;gap:14px;font-variant-numeric:tabular-nums}
.lbl{display:block;font-size:11px;color:var(--ink2)}.negv{color:var(--neg)}
.metrics>div{min-width:70px;font-variant-numeric:tabular-nums}
.spark .pos{fill:var(--pos)}.spark .neg{fill:var(--neg)}.spark .base{stroke:var(--base);stroke-width:1}
.pill{font-size:12px;padding:3px 8px;border-radius:12px;border:1px solid var(--line);white-space:nowrap}
.pill.cheap{border-color:var(--good);color:var(--good)}.pill.dear{border-color:var(--neg);color:var(--neg)}
.pill.loss{color:var(--neg)}
.news{margin:10px 0 0;padding-left:18px;font-size:13px}.news li{margin:4px 0}
.news a{color:var(--ink)}.flag{color:var(--neg);font-size:10px}
.summary{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px;font-size:14px}
footer{font-size:12px;color:var(--ink2);margin:24px 0}
.qbox{margin-top:10px;padding-top:8px;border-top:1px dashed var(--line)}
.qeps{margin-top:4px}
.perf{display:block;margin-top:6px;max-width:420px}
.perf .pos{fill:var(--pos)}.perf .neg{fill:var(--neg)}.perf .base{stroke:var(--base);stroke-width:1}
.perf text{font-size:11px;fill:var(--ink)}.perf .plab{fill:var(--ink2)}
.perf .pval{font-variant-numeric:tabular-nums}
.w52{margin-top:6px}
.rng{display:flex;align-items:center;gap:6px;margin-top:4px;max-width:420px}
.rbar{position:relative;flex:1;height:6px;border-radius:3px;background:var(--line)}
.rbar i{position:absolute;top:-3px;width:4px;height:12px;margin-left:-2px;border-radius:2px;background:var(--ink)}
.divbox{margin-top:10px;padding-top:8px;border-top:1px dashed var(--line)}
.divs{margin:6px 0 0;padding-left:18px;font-size:14px}.divs li{margin:4px 0}
.prediv{margin:6px 0 2px}
.pill.upcoming{border-color:var(--pos);color:var(--pos)}
.tag{font-size:10px;font-weight:600;padding:1px 6px;border-radius:8px;border:1px solid var(--line);letter-spacing:.3px}
.tag.confirmed{color:var(--good);border-color:var(--good)}
.tag.speculative{color:#b26b00;border-color:#b26b00;border-style:dashed}
.tag.results{color:var(--ink2)}
@media (prefers-color-scheme:dark){.tag.speculative{color:#fbb315;border-color:#fbb315}}
.upc{margin:6px 0 0;padding-left:18px}.upc li{margin:3px 0}
"""


def build(by_sector, news_map, meta, divs=None, div_news=None, perf=None):
    perf = perf or {}
    divs = divs or {}
    div_news = div_news or {}
    sectors = [s for s in SECTOR_ORDER if s in by_sector] + [s for s in by_sector if s not in SECTOR_ORDER]
    nav = "".join(f'<a href="#s{i}">{esc(s)}</a>' for i, s in enumerate(sectors))
    drops = [r for s in sectors for r in by_sector[s]
             if r["pct"] is not None and r["pct"] <= config.DROP_THRESHOLD_PCT]
    drop_txt = (", ".join(f"{r['ticker']} {r['pct']:+.1f}%" for r in drops)
                if drops else f"None at {config.DROP_THRESHOLD_PCT:.0f}% or worse")
    upcoming = sorted(
        [(d, t) for t, rows in divs.items() for d in rows
         if (d["qualification_date"] or "") >= TODAY.isoformat() or (d["payment_date"] or "") >= TODAY.isoformat()],
        key=lambda x: x[0]["qualification_date"] or x[0]["payment_date"])
    if upcoming:
        upc = "".join(f'<li><b>{esc(t)}</b> {esc(d["type"])} N{d["amount"]:,.2f} · qualifies '
                      f'{short_date(d["qualification_date"])} · pays {short_date(d["payment_date"])}</li>'
                      for d, t in upcoming if d["amount"] is not None)
        upc_html = f'<ul class="upc">{upc}</ul>'
    else:
        upc_html = ' <span class="muted">None announced for watchlist stocks yet.</span>'
    recent = sorted([n for v in div_news.values() for n in v], key=lambda n: n["found"], reverse=True)
    n_conf = sum(1 for n in recent if n["kind"] == "confirmed")
    n_spec = sum(1 for n in recent if n["kind"] == "speculative")
    div_summary = (f'<div class="summary" style="margin-top:10px"><b>Upcoming dividends:</b>{upc_html}'
                   f'<div class="small" style="margin-top:6px"><b>Dividend news, last 30 days:</b> '
                   f'<span class="tag confirmed">CONFIRMED</span> {n_conf} · '
                   f'<span class="tag speculative">SPECULATIVE</span> {n_spec}. '
                   f'<span class="muted">Speculative = analyst talk, rumours or social posts not yet '
                   f'confirmed by an NGX filing.</span></div></div>')
    body = []
    for i, s in enumerate(sectors):
        items = by_sector[s]
        body.append(f'<h2 id="s{i}">{esc(s)} <span class="muted small">({len(items)} stocks, '
                    f'cheapest P/E first)</span></h2>')
        body.extend(card(r, news_map.get(r["ticker"]), divs.get(r["ticker"]), div_news.get(r["ticker"]),
                         perf.get(r["ticker"])) for r in items)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NGX Watchlist</title><style>{CSS}</style></head>
<body><main>
<h1>NGX Watchlist</h1>
<div class="muted small">Updated {esc(meta['updated'])} · Prices: {esc(meta['source'])} ({esc(meta['trade_date'])})</div>
{'<div class="summary" style="margin-top:8px"><b>Price sources could not be reached on this run.</b> Prices below may be missing; the next run will try again.</div>' if meta['source'] == 'unavailable' else ''}
<div class="summary" style="margin-top:10px">
<b>Big drops today:</b> {esc(drop_txt)}<br>
<span class="muted small">P/E = share price ÷ latest earnings per share (trailing 12 months where available).
“Cheap/expensive vs sector” compares each P/E with the sector median. US$ EPS converted at
N{meta['fx']:,.0f}/$ ({esc(meta['fx_src'])}). ● marks headlines that may move the price.</span>
</div>
{div_summary}
<nav>{nav}</nav>
{''.join(body)}
<footer>EPS history from company annual reports (data/eps.csv) and dividend history (data/dividends.csv)
— update them when new results and dividends are announced. Dividend yield = cash dividends paid in the last
12 months ÷ today's price. This page is an automated screen, not investment advice.</footer>
</main></body></html>"""


def main():
    watch = load_watchlist()
    eps = load_eps()
    if "--prices-json" in sys.argv:
        path = sys.argv[sys.argv.index("--prices-json") + 1]
        saved = json.loads(Path(path).read_text())
        prices, source, trade_date = saved["prices"], saved["source"], saved["trade_date"]
        fx, fx_src = saved.get("fx", config.FALLBACK_USD_NGN), "saved"
    else:
        prices, source, trade_date = fetch_prices(prefer_live=False)
        fx, fx_src = usd_ngn_rate(config.FALLBACK_USD_NGN)
    global FX_FOR_CARDS
    FX_FOR_CARDS = fx
    by_sector = analyse(watch, prices, eps, fx, load_quarterly())
    divs = load_dividends()
    global PRE_DIV
    if "--prices-json" in sys.argv or "--no-perf" in sys.argv:
        PRE_DIV = dividend_prices.load()
    else:
        try:
            PRE_DIV = dividend_prices.update(divs)
        except Exception as e:  # noqa: BLE001
            print(f"Pre-dividend price lookup failed: {e}")
            PRE_DIV = dividend_prices.load()
    div_news = {}
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        for n in json.loads(DIV_STATE.read_text()).get("news", []):
            if n.get("found", "") >= cutoff:
                div_news.setdefault(n["ticker"], []).append(n)
        for v in div_news.values():
            v.sort(key=lambda n: n["found"], reverse=True)
    except (FileNotFoundError, json.JSONDecodeError):
        pass

    news_map = {}
    if "--no-news" not in sys.argv:
        for w in watch:
            news_map[w["ticker"]] = company_news(w["news_terms"], days=config.NEWS_LOOKBACK_DAYS,
                                                 limit=config.HEADLINES_PER_COMPANY)
            time.sleep(0.5)

    meta = {
        "updated": datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC"),
        "source": source, "trade_date": trade_date, "fx": fx, "fx_src": fx_src,
    }
    OUT.parent.mkdir(exist_ok=True)
    # Price performance (1M-3Y, 52-week). Saved so the page can be rebuilt without refetching.
    perf = {}
    if "--prices-json" in sys.argv or "--no-perf" in sys.argv:
        try:
            perf = json.loads(PERF_STATE.read_text()).get("performance", {})
        except (FileNotFoundError, json.JSONDecodeError):
            perf = {}
    else:
        tickers = [w["ticker"] for w in watch]
        added = append_history(prices, trade_date, tickers)
        print(f"Logged {added} closing prices to data/price_history.csv")
        perf = build_performance(watch, prices)
        try:  # keep the last good figures for stocks a source couldn't supply today
            old = json.loads(PERF_STATE.read_text()).get("performance", {})
            for t, v in old.items():
                if not any(perf.get(t, {}).get(k) is not None for k in ["1M", "3M", "6M", "1Y"]) and v:
                    perf[t] = {**v, "note": ((v.get("note") or "") + " (last available figures)").strip()}
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        PERF_STATE.write_text(json.dumps({"updated": TODAY.isoformat(), "performance": perf},
                                         indent=1, sort_keys=True, default=str) + "\n")
    OUT.write_text(build(by_sector, news_map, meta, divs, div_news, perf), encoding="utf-8")
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
