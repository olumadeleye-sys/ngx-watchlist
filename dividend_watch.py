name: Dividend and results watch

on:
  schedule:
    - cron: "15 6-21 * * *"
  workflow_dispatch:
    inputs:
      reminders:
        description: "Also send qualification-date reminders now"
        type: boolean
        default: false

permissions:
  contents: write

concurrency:
  group: ngx-watchlist
  cancel-in-progress: false

jobs:
  watch:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-python@v6
        with:
          python-version: "3.12"
          cache: pip
      - run: pip install -r requirements.txt
      - name: Check dividend and results news
        env:
          NTFY_TOPIC: ${{ secrets.NTFY_TOPIC }}
          X_BEARER_TOKEN: ${{ secrets.X_BEARER_TOKEN }}
        run: python dividend_watch.py ${{ inputs.reminders && '--reminders' || '' }}
      - name: Save state
        run: |
          git config user.name "ngx-watchlist-bot"
          git config user.email "actions@users.noreply.github.com"
          git add state
          git diff --cached --quiet || (git commit -m "Update dividend watch state" && git pull --rebase && git push)
