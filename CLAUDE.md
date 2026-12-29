# Deal Sniper — Project Guide for Claude

Deal Sniper is a Flask web app that finds underpriced authentic designer resale clothing across 11 free marketplaces, with authenticity scoring, zero-shot CLIP visual search, and automatic English translation for Japanese/Korean listings.

- **Live URL:** https://deal-sniper-8yzt.onrender.com
- **Repo:** https://github.com/matthewcjacob1357-a11y/deal-sniper (`master` branch)
- **Hosting:** Render Free Tier (`srv-dce20qafngtc739sb4p0`, 512 MB RAM hard limit, `gunicorn app:app --workers 1 --threads 2 --timeout 120`)
- **Database:** Free Neon Postgres in production (`DATABASE_URL` in Render env vars); local dev and tests use SQLite automatically when `DATABASE_URL` is unset.

## Hard Constraints
1. **$0 / free only:** No paid APIs, paid proxies, or paid hosting add-ons. Respect `robots.txt` and normal rate limits; no Cloudflare/captcha evasion or login-walled scraping.
2. **512 MB RAM hard ceiling (Render free tier):**
   - Never load heavy ML models into RAM (keep peak RSS well under 300 MB).
   - ONNX CLIP visual search (`dealsniper/vision.py`) is lazy-loaded with weight pre-packing disabled, 1 intra-op thread, glibc `MALLOC_ARENA_MAX=2`, and `dealsniper/memory.py` helpers (`trim()`, pause background poller during live visual search + cooldown). Do not remove these guardrails.
   - After deploying, log in as admin and check `/healthz` to confirm `rss_mb` and `peak_rss_mb` stay healthy. Anonymous `/healthz` returns only `{ok}`.
3. **UI & Filter Parity Rule (required):**
   - Any UI, filtering, sorting, or display feature added to the main feed (`/`) **must** also apply consistently across every other listing surface:
     - `/` (main feed)
     - `/watch/<id>` (both **Leads** and **Flagged** tabs)
     - `/search` (Image Search)
     - `/saved` (Saved/Bookmarked listings)
     - `/feed.json` and `/api/search`
     - Both **Product Gallery** and **Compact Table** layouts.
4. **Never commit secrets** (`DATABASE_URL`, admin passwords, API keys, webhooks).

## Architecture Overview
- `app.py` — Flask routes, template rendering, display cookies (`ds_layout`, `ds_img_size`, `ds_translate`), `/healthz`, `/feed.json`, `/api/search`.
- `gunicorn.conf.py` + `app.start_background()` — Start every background thread in the gunicorn worker. Render runs gunicorn with `--preload`, so **never start a thread on import**: it would live in the master process, sharing no memory with the pages.
- `poller.py` — Inline background poller (`DS_INLINE_POLLER=1`) that scans watches and runs non-blocking translation backfill.
- `dealsniper/sources.py` — 11 active free scrapers:
  - Domestic US (used for market comps): **Grailed**, **Poshmark**, **2nd Street USA**
  - International (USD + landed cost, excluded from US comps): **Yahoo! Auctions Japan**, **Rakuma (fril.jp)**, **Bunjang Global (KR)**, **VSP Consignment (CA)**, **Kindal (JP)**, **TreFac Style (JP)**, **Marrkt (UK)**
  - **Archive Reloaded (US)** is domestic but kept out of US comps (retail prices).
  - Kindal, Archive Reloaded and Marrkt share one connector: add a shop with an entry in `SHOPIFY_SHOPS` (+ `scoring.PLATFORM_TRUST`, and `shipping.ORIGIN` for an import). Tests: `tests/test_shops.py`.
  - **eBay** (official Browse API, US comp) is built and turns on when `EBAY_CLIENT_ID`/`EBAY_CLIENT_SECRET` are set; `/ebay/account-deletion` answers eBay's required account-deletion webhook (`EBAY_VERIFICATION_TOKEN`). The same keys power `ebay_intl` (eBay UK/DE/FR/IT, platforms "eBay UK" etc.: imports, USD-converted, landed cost = seller's stated US shipping + duty via `shipping.SELLER_SHIPS`, hourly cache + daily call cap). Setup steps in README "Turning on eBay". See `research/MARKETPLACES.md` for audited sites.
- `dealsniper/db.py` — Dual SQLite/Postgres data layer (`listings`, `watches`, `translations`, safe boot migrations).
- `dealsniper/authenticity.py` & `dealsniper/scoring.py` — Authenticity checks, red-flag scoring, comp pricing. `authenticity.too_cheap`: peer listings under 30% of market never reach Verified Lead.
- `dealsniper/facets.py`, `dealsniper/filters.py`, `dealsniper/sorting.py` — Gender inference (EN/JP/KR), size matching, keyword (`q`) + price-range filters, sorting.
- `dealsniper/query.py` — Text search on every surface: plurals, synonyms, brand short names, JP/KR names, `-word`, `"phrase"`, `OR`, typo fixing. `templates/_qmatch.html` is the same matcher in JS (instant filters on `/search` and `/saved`); change both together (`tests/test_query.py` compares them). A text search ranks good matches first, then lowest price incl. estimated shipping (`sorting.cheapest_match`); another maker's item that only borrows the brand name (`filters.borrowed_brand`) ranks last, and `scan.search_deals` looks through all scored deals. `/search` and `/api/search` also work with typed words only (`search.text_search`; no photo, no CLIP).
- `dealsniper/suggest.py` + `templates/_suggest.html` — Search-bar autofill on every search box (`data-suggest` on `/`, `/watch`, `/search`, `/saved`): recent searches (localStorage `ds_recent`), watches, brands (short/JP names, typo-tolerant), their models, garments, "brand + garment". Word list + live deal counts from `/api/suggest` (cached 10 min), ranked in the browser. Tests: `tests/test_suggest.py`.
- `dealsniper/vision.py`, `dealsniper/tagger.py`, `dealsniper/search.py`, `dealsniper/taxonomy.py` — CLIP visual search, zero-shot tagging, color/pHash reranking.
- `extension/` + `dealsniper/appraise.py` — Browser extension (Manifest V3) and its `/api/appraise` endpoint. Never make it read marketplace pages (no content scripts / `scripting`): their terms ban it, see `research/EXTENSION_TERMS.md`.
- `dealsniper/shipping.py` — Shipping-cost predictor: garment weight/box from the title (EN/JP/KR), Buyee + Japan Post EMS (JP), Bunjang partners + Korea Post K-Packet/EMS (KR), destination duty/VAT. Feeds `scoring.landed_cost` and re-prices flip math per visitor (`ds_country` cookie, `/shipping` page). Sources in `research/SHIPPING.md`.
- `dealsniper/auctions.py` — Live Yahoo JP auctions: time left + estimated final price (bids, watchers, time left, Yahoo closed-auction comps). The estimate becomes the listing's `price` so filters, flip math and landed cost use it; the bid lives in `listing['auction']`. "Ending soon" = `sort=ends` + `auction=1` filter, on every listing surface.
- `dealsniper/availability.py` — Hides ended auctions (`listings.ends_at`, by the clock) and sold/deleted items (`listings.gone`, from a background re-check of item pages, feed first). **Any new query that shows listings must include `availability.live_sql()`.** Rows are kept: sold prices stay comps, and Saved / the deal page label them. Missing from a scan is never treated as sold. New marketplace: add its item URL to `_URLS` and, if it has no schema.org Product data, a case in `parse`. Not covered: email alerts, eBay. Tests: `tests/test_availability.py`.
- `dealsniper/email_alerts.py` — Listings from the owner's saved-search emails (Vestiaire, The RealReal, Mercari, eBay…): a Gmail Apps Script posts each email to `/email-alerts/ingest` (Bearer key, hash in `settings`), `scan.fetch_all` adds the ones that fit each watch. Rows have `location = "Email alert"` (pill in `_via.html`), are never comps, and expire after `DS_EMAIL_DAYS`. The feed is public: never store or show a raw link or image URL from an email.
- `dealsniper/translate.py` — Free keyless EN translation for JP/KR titles & conditions (multi-provider chain with per-provider cooldowns, 2,000-entry LRU + Postgres `translations` cache, built-in fashion glossary fallback).
- `templates/` — Jinja2 templates (`_card.html`, `index.html`, `watch.html`, `search.html`, `saved.html`, `settings.html`, etc.).

## Running & Testing Locally
```bash
# Run the full test suite (SQLite, mocked HTTP, no secrets needed)
pytest -q
# (or on the box: dsvenv/bin/python -m pytest -q)

# Run the dev server locally
python app.py
```

Always run `pytest -q` before pushing to `master`.

## Deploying
- Check Render dashboard (`deal-sniper` web service) for whether **Auto-Deploy** is enabled on `master`. If Auto-Deploy is disabled, click **Manual Deploy → Deploy latest commit** after pushing.
