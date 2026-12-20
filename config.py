"""Settings you can change. Secrets (ntfy topic, API key) go in GitHub Secrets, not here."""

# Alert when a stock is down this much or more on the day (percent, negative).
DROP_THRESHOLD_PCT = -5.0

# Number of news headlines to attach to each alert / show per company in the report.
HEADLINES_PER_ALERT = 3
HEADLINES_PER_COMPANY = 3

# Only show news from the last N days.
NEWS_LOOKBACK_DAYS = 7

# Used only if the live USD/NGN rate can't be fetched (for Seplat and Airtel, which report EPS in US dollars).
FALLBACK_USD_NGN = 1400.0  # official NFEM rate was about N1,393-1,399 in mid-Dec 2026

# A stock is flagged "cheap vs sector" if its P/E is below this fraction of its sector median P/E.
CHEAP_VS_SECTOR = 0.75
EXPENSIVE_VS_SECTOR = 1.5

# ---- Dividends -------------------------------------------------------------
# Push a reminder this many days before a watchlist stock's dividend qualification date.
QUALIFICATION_REMINDER_DAYS = [7, 2]

# Also push when a company publishes results but no dividend is mentioned yet.
RESULTS_ALERTS = True

# Optional X (Twitter) search for dividend talk. Needs the X_BEARER_TOKEN secret.
# X charges about US$0.005 per post returned, so this caps the daily spend (100 posts = about US$0.50).
X_MAX_POSTS_PER_DAY = 100
X_CHECK_HOURS_UTC = [8, 18]  # X is searched only on these runs to keep costs down

# ---- Price performance ------------------------------------------------------
# Optional iTick token (free account at itick.org) for full price history: 3-year change and 52-week high/low.
# Without it, 1M-1Y changes come from afx.kwayisi.org and the 3-year change uses 29 Dec 2023 closing prices.
ITICK_SECONDS_BETWEEN_CALLS = 13  # the free plan allows about 5 calls a minute
