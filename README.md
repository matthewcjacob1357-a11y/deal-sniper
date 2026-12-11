# Deal Sniper (fashion)

Comp-based resale deal monitor for designer and streetwear clothing. It watches
Grailed, Poshmark and Yahoo! Auctions Japan (eBay once its free Browse API keys
are approved), throws out noise and likely fakes, prices every listing against
a rolling market baseline, and pings you when something is genuinely under
market after fees.

## Run it
```bash
python3 -m venv dsvenv && dsvenv/bin/pip install -r requirements.txt
dsvenv/bin/python app.py                     # dashboard on http://127.0.0.1:5055
dsvenv/bin/python poller.py --once --force   # scan every enabled watch now
dsvenv/bin/python poller.py                  # loop forever, each watch on its own interval
dsvenv/bin/python -m pytest -q               # 45 tests
```

## How a scan works
1. **Fetch:** only robots.txt-allowed pages or official APIs, one request per host every 3 s, gzip, short cache. A 401/403/429 is recorded as "blocked" and never retried around.
2. **Filter:** wrong item (must-include/exclude terms), WTB/ISO, accessories and packaging, incomplete pairs, kids' sizes, keyword-stuffed titles, replica wording (context-aware), plus batch-level counterfeit clusters.
3. **Comp pool:** every clean listing from the last 30 days on the platform you resell on (all platforms if it has fewer than 8 listings). Median after outlier trimming, × asking→sold haircut (default 85%). Japan imports are scored but never become comps.
4. **Score:** discount vs market, net profit after resale fees + shipping (+ proxy, intl shipping and duty for imports), ROI, confidence (comp count, spread, platform, condition, too-good-to-be-true penalty, unknown size).
5. **Alert:** new listing or ≥5% price drop that clears the watch's discount / profit / confidence bars, in your sizes, under your max price. Discord webhook, generic JSON webhook, or poll `/feed.json`. The first scan of a watch only builds comps.

## Sources (tested 2026-12-11)
Live: Grailed designer/category pages, Poshmark brand pages with `?query=`, Yahoo! Auctions Japan search, (Craigslist and Reverb parsers kept for non-fashion later).
Pending: eBay Browse API (set `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET`).
Blocked: Depop (403), Facebook Marketplace (robots + login), Mercari US (403), Vestiaire (/search and /api disallowed), The RealReal (403), Vinted US (API needs a session), Buyee (403), Mercari JP (client-side only).

## Deploy (Render free tier)
`render.yaml` is included. Set `DS_ADMIN_PASSWORD` (required before going public; it locks editing, scanning and alert settings), optionally `DISCORD_WEBHOOK_URL`. `DS_INLINE_POLLER=1` runs the poller inside the web process because free Render has no background workers; free services sleep after 15 min idle and the disk is wiped on each deploy, so either ping `/healthz` every 10 min or run `poller.py` somewhere always-on.
