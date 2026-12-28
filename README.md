# NGX Watchlist

Free, automatic tracking of 38 leading Nigerian Exchange stocks across 7 sectors:

- **Phone alert** when any stock falls **5% or more in a day**, with the latest news headlines about that company.
- **Daily report page** (works on your phone): stocks grouped by sector, EPS for the last 3 financial years,
  2026 year-to-date EPS from quarterly results (Q1, H1, 9M) compared with the same period of 2025,
  a bar chart of share-price change over 1 month, 3 months, 6 months, 1 year and 3 years, the 52-week
  change (and 52-week high/low range when price history is available),
  P/E compared with the sector median, dividends (amount, qualification date, register closure, payment date,
  12-month yield, and the share price on the last trading day before the latest dividend's qualification date,
  with the change since) and recent news. Headlines that may move the price are marked ●.
- **Dividend alerts**, checked every hour, every day:
  - **CONFIRMED**: news reports that a company has declared or proposed a dividend (or an NGX filing link).
  - **SPECULATIVE**: analyst talk, "expected/could/plans to" stories and anything from X. Treat as rumour.
  - **RESULTS**: new results with no dividend mentioned yet.
  - **Reminders** 7 and 2 days before a watchlist stock's qualification date.

Everything runs on **GitHub Actions** (free) and alerts arrive through the free **ntfy** app.

| When (Mon–Fri) | What runs | Needs |
|---|---|---|
| Every 30 min, 10:00–14:30 Lagos time | Live drop check | Optional free NGN Market API key |
| 21:00 Lagos time | Closing-price drop check + report rebuild | Nothing extra |
| Hourly, 07:15–22:15 Lagos time, every day | Dividend and results news | Nothing extra (X is optional) |

Without an API key you still get alerts, but once a day after the close, not during trading.

---

## One-time setup (about 15 minutes)

### 1. Phone alerts (ntfy)
1. Install **ntfy** from the App Store or Google Play.
2. Tap **+**, and subscribe to a topic with a hard-to-guess name, e.g. `ngx-alerts-d2a9f8bbd7`.
   Anyone who knows the name can read the alerts, so keep it private.

### 2. GitHub
1. Sign in at github.com (create a free account if needed).
2. Create a new **public** repository called `ngx-watchlist`
   (public is needed for the free report page; your alert topic and API key stay secret).
3. Upload all the files from this folder, keeping the folder structure
   (including the `.github/workflows` folder).

### 3. Secrets
In the repository: **Settings → Secrets and variables → Actions → New repository secret**
- `NTFY_TOPIC` = your ntfy topic name (step 1)
- `NGNMARKET_API_KEY` = *(optional)* free key from ngnmarket.com (API → Free plan) for live intraday checks
- `ITICK_TOKEN` = *(optional, free)* token from itick.org. Adds the 52-week high/low range and a true
  rolling 3-year change from weekly price history. Without it, 1M–1Y changes come from afx.kwayisi.org and
  the 3-year change is measured from the NGX closing price on 29 Dec 2023. The free plan allows about
  5 calls a minute, so the daily job takes about 8 minutes longer with it.
- `X_BEARER_TOKEN` = *(optional, paid)* bearer token from developer.x.com to include X posts in dividend
  alerts. X charges about US$0.005 per post read; the script caps it at 100 posts a day (about US$0.50/day,
  usually far less). Change `X_MAX_POSTS_PER_DAY` in `config.py`.

### 4. Report page
**Settings → Pages →** Source: *Deploy from a branch* → Branch: `main`, folder: `/docs` → Save.
Your page will be at `https://<your-github-username>.github.io/ngx-watchlist/`.
Tapping an alert on your phone opens it.

### 5. Switch it on and test
1. Open the **Actions** tab and enable workflows if GitHub asks.
2. Choose **End-of-day alerts and report → Run workflow**, tick *Send a test notification*, then run.
3. You should get a test alert within a minute or two, and the report page will update.

---

## Changing things

- **Alert level**: `DROP_THRESHOLD_PCT` in `config.py` (default `-5.0`).
- **Add or remove stocks**: edit `data/watchlist.csv` (ticker, name, sector, news search terms separated by `|`).
- **Pre-dividend price**: looked up automatically from the NGX's daily price list PDF once a dividend's
  qualification date has passed, and saved in `data/dividend_prices.csv`.
- **Dividends**: when a dividend is confirmed, add a row to `data/dividends.csv` (type, amount, qualification
  date, register closure date, payment date). The report and the qualification reminders read from this file.
  For some interim rows the type was inferred from the payment timing, and where the register closure date
  wasn't published it is left blank.
- **New quarterly results**: add a row to `data/eps_quarterly.csv` with the year-to-date EPS (Q1, H1, 9M)
  and the same period of the previous year. Set `use_for_ttm` to `yes` and the P/E switches to a
  trailing-12-month figure (latest full year − same period last year + year to date). A RESULTS push
  tells you when new numbers are out.
- **New annual results**: add a row to `data/eps.csv` for each company when its full-year results are out
  (and update the `TTM` row after each quarter if you want the P/E to stay current).
  Seplat and Airtel Africa report EPS in US$ — enter them as `USD`; they are converted at the live rate.

## Price history
The daily job saves each stock's closing price to `data/price_history.csv`. Over time this builds the
tool's own history, so 52-week high/low and longer changes become available even without iTick.
Price changes are not adjusted for rights issues; known bonus issues are adjusted in
`data/price_anchors.csv` (`adjust_factor`).

## Data sources
- Live prices: NGN Market API (free tier, 3,000 calls/month; this uses about 220).
- Closing prices: afx.kwayisi.org/ngx (free, end of day).
- EPS: company annual reports, collected December 2026.
- 2026 quarterly EPS: stockanalysis.com quarterly statements, plus company filings and results coverage
  (Nairametrics, africanfinancials.com) where quarterly data was incomplete. Wema Bank and FCMB publish
  annualised interim EPS; their 9M figures are shown un-annualised so they compare with everyone else.
  CWG's 9M 2026 EPS and UBA's and Fidelity's H1 2026 EPS were not available.
- Dividends 2025–2026: stockanalysis.com dividend history and NGX dividend trackers, collected December 2026.
  Seplat and Airtel Africa dividends are declared in US$ and shown at the naira amount paid.
- Price changes: afx.kwayisi.org stock pages (1M, 3M, 6M, 1Y, YTD); 3-year base prices from the NGX
  "Shares Outstanding" list of 29 Dec 2023; optional iTick weekly prices.
- News: Google News (Nigeria edition).
- US$/₦ rate: open.er-api.com.

## Notes
- GitHub may run scheduled jobs a few minutes late at busy times.
- Dividend alerts are based on news headlines. A CONFIRMED alert means a news outlet reported a declaration;
  always check the company's NGX filing before acting.
- A drop alert is sent once per stock per day, and again if it falls a further 3 points.
- Dangote Refinery (DANGREF) listed recently, so it has no EPS history yet.
- Transcorp Power's FY2023 EPS (N92.25) is far above later years; check it against the annual report before relying on its trend.
- This is an automated screen, not investment advice.
