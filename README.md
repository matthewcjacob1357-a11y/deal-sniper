# Deal Sniper: designer & streetwear resale, with an authenticity gate

Deal Sniper watches public resale listings (Grailed, Poshmark, Yahoo! Auctions Japan; eBay once API keys are added) for designer and streetwear pieces priced under their real market value. It does the fee and import math and alerts you, but only after each listing gets through a five-signal **Authenticity Engine** that quarantines likely fakes and filters noise. Quarantined listings are never used as market comps, so fake rings can't drag the "market price" down.

Everything runs on free tiers: Render free web service, Neon free Postgres (SQLite locally), and the open-source CLIP ViT-B/32 int8 ONNX model.

## Visual search
* **Search by photo, for any clothing item** (`/search`, `/api/search?live=1`): upload a photo, paste an image link, or paste an official product page link (title, brand, price and main photo are extracted). Optional brand/keyword hint.
  * **Zero-shot detection:** the photo's CLIP image embedding is compared with 171 precomputed CLIP *text* embeddings (`dealsniper/assets/clip_tags.npz`, 160 KB; garments, colours, materials/styles and 75 brands + "no visible brand"), built once offline by `tools/build_tag_embeddings.py`. Render never loads the text model, so detection costs one matrix multiply.
  * **Routing** (`dealsniper/taxonomy.py`): the hint or product page wins over the photo; a brand from the photo is only used for routing when CLIP is ≥ 60 % sure (otherwise one extra Yahoo JP query tries the best guess). Brand known → Grailed `designers/<slug>/<category>` + Poshmark brand page; unknown → Grailed `/categories/<dept>` + Poshmark category page; Yahoo! Auctions Japan always gets a Japanese query (brand katakana + garment, e.g. `プラダ ローファー`).
  * **Live rerank:** sources are fetched in parallel; as each returns, its best ≤ 8–12 noise-filtered listings start downloading thumbnails (2 polite lanes per image CDN). ≤ 24 photos, 20 s hard budget. Ranked by `0.70 × CLIP + 0.15 × colour + 0.15 × hash` plus a category-agreement bonus (+0.08 same garment, +0.03 same department); strong indexed matches of the same garment are merged in. 12 live searches per hour per visitor.
  * **Watch this item** pre-fills a new watch (brand, sources, Yahoo JP query, retail) and attaches the search photo as its reference image.
  Without the model the ranking falls back to colour + hashes.
* **Reference photos per watch**: add them by upload, image URL, or an official product page (JSON-LD, Shopify, or OpenGraph import, which also pulls the retail price). Every scanned listing is checked against them (signal S5).

## Authenticity Engine (`dealsniper/authenticity.py`)
| | Signal | Evidence |
|-|-|-|
| S1 | Visual reuse graph | pHash/dHash across sellers, platforms and 60 days of history; stock "studio" photos on cheap peer listings. A single cross-post at the same price is allowed. |
| S2 | Agent QC heuristics | flat green cutting-mat or grey-table borders (textured grass is excluded); square framing; Weidian, Taobao, W2C and QC cues |
| S3 | Price manifold | robust median/MAD z-score vs. clean comps plus a retail anchor, conditioned on condition; flags lower-tail bunches of "new" items; worn or flawed cheap items are kept as possible thrift steals |
| S4 | Seller graph | cheap bulk "new" stock, copy-paste title rings (word-shingle Jaccard after dropping boilerplate), machine-generated titles |
| S5 | Reference gate | CLIP plus colour against the watch's reference photos (wrong model, accessories, wrong colourway) |

The score starts at 90, and every badge adds or subtracts points. The verdict is one of **Verified Lead**, **Review Carefully**, **Quarantined: Likely Fake** or **Filtered: Noise**. Each watch has a "Suspected Fakes & Filtered" tab that shows the reasons. "Verified" means nothing suspicious was found; it is not an authentication.

## Run it
```bash
python -m venv dsvenv && dsvenv/bin/pip install -r requirements.txt
./build.sh                       # optional: downloads the 89 MB CLIP model into models/
dsvenv/bin/python -m pytest -q
dsvenv/bin/python poller.py --once --force --no-alerts
dsvenv/bin/flask --app app run
```
Environment variables: `DATABASE_URL` (Postgres, optional), `DS_ADMIN_PASSWORD`, `DS_SECRET_KEY`, `DS_IP_SALT`, `DS_INLINE_POLLER=1`, `DISCORD_WEBHOOK_URL`, `EBAY_CLIENT_ID`/`EBAY_CLIENT_SECRET`/`EBAY_VERIFICATION_TOKEN` (see below), `DS_DISABLE_CLIP=1`.

## Turning on eBay (free Browse API)
eBay's search pages are robots-disallowed, so eBay runs only through its official Browse API. Keys are free
(5,000 calls a day by default; a 30-minute poll of the 12 starter watches uses about 600).

1. **Developer account.** Sign up at developer.ebay.com with any eBay account and wait for the approval email
   (usually within a business day).
2. **Webhook token first.** eBay keeps a Production keyset disabled until the app answers its Marketplace Account
   Deletion check. Make a random token of 32-80 letters, digits, `_` or `-` (e.g. `python -c "import secrets;
   print(secrets.token_urlsafe(48))"`), add it in Render > deal-sniper > Environment as `EBAY_VERIFICATION_TOKEN`,
   and deploy.
3. **Point eBay at it.** In the developer portal: Application Keys > Production > Notifications (Marketplace
   Account Deletion). Enter an alert email, the endpoint `https://deal-sniper-8yzt.onrender.com/ebay/account-deletion`
   and the same token, then Save. eBay calls the endpoint and shows a green check when the challenge passes.
   Set `EBAY_DELETION_ENDPOINT` to that exact registered HTTPS URL. On Render the challenge refuses to run without it.
4. **Copy the Production keys.** On Application Keys > Production copy the App ID (Client ID) and Cert ID
   (Client Secret) into Render as `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`, and deploy. Use Production, not Sandbox.
5. **Check.** Log in as admin: `/healthz` shows `"ebay": {"keys": true, "deletion_webhook": true}`, `/sources` shows eBay as live, and
   on that boot every starter watch gets an eBay search once (`seeds_v5_ebay`). New watches and image searches add
   eBay automatically when a brand is known. A watch's status shows `blocked: eBay rejected the API keys` if the
   keyset is wrong or still disabled.

What it fetches: US-located Buy It Now / Best Offer items in Clothing, Shoes & Accessories (auction-only items are
skipped because their price is just the current bid), newest first, filtered to the watch's brand. eBay items are
US comps like Grailed and Poshmark; the seller's stated shipping (cheapest option, quoted to a generic US ZIP,
`DS_EBAY_ZIP`, default 10001) is used, and calculated-at-checkout shipping falls back to the watch's default.
Only the seller name is stored, and the deletion webhook blanks it when eBay says that account was closed.

### eBay UK, Germany, France and Italy
The same keys also search eBay UK, DE, FR and IT (`ebay_intl` source) for items located there whose sellers ship to
the US. Prices are converted to USD; the landed cost is the seller's own stated shipping to the US plus US duty
(the shipping predictor estimates a tracked parcel by weight when no price is stated, and for visitors outside the
US). These are imports, kept out of the US comp pool. Every watch with an eBay search gets the four sites once
(`seeds_v6_ebay_intl`); new watches and image searches add them automatically. Each site is searched at most about
hourly per query (`DS_EBAY_INTL_TTL`) and international calls stop for the day at `DS_EBAY_DAILY_CAP` (4,500) so the
free 5,000-call quota is never exceeded; 12 watches use roughly 1,700 calls a day in total. Queries are in English,
so model names (Geobasket, Ramones, Alpha SV) match best; generic words such as "coat" find fewer German/French/Italian
listings.

## Email alerts: sites that can't be scanned (`dealsniper/email_alerts.py`)
Some marketplaces refuse automated visits but will email you new matches for a saved search. A small Google Apps Script in
your own Gmail sends those emails to `POST /email-alerts/ingest`, and the listings that fit a watch (its brand and
must-include words) are scored on that watch's next scan, with an "email alert" pill on every page. Free: no mail
service, no extra host.

1. Turn on **email** alerts for your saved searches on the marketplaces.
2. Log in as admin, open Settings > Email alerts (`/email-alerts`) and choose **Create my script**. The key inside is shown once
   (only its hash is stored); **Replace my script** makes a new key and turns the old one off.
3. Paste it into a new project at script.google.com, pick `setup`, press Run and approve. It then checks every 15 minutes.
4. `/email-alerts` lists each email with how many listings were read. You can also upload one saved `.eml` there to try it.

* **What sends email** (help pages, December 2026): eBay does by default; Vestiaire and Mercari can, in batches. Depop's saved
  searches are push-only and Vinted documents no saved-search email. Fashionphile offers alerts
  without naming the channel, and The RealReal's alert emails are unconfirmed. No marketplace documents its email's contents.
* **Reading** follows the layout, not one site's template: the smallest part of the email around a price that also has a name
  and a link. It was checked against a real eBay item email. Emails with photos but no prices can't be scored; they
  show up as "had no price".
* **Privacy.** The app has no mailbox access and stores only the listings and the email's subject line (admin-only). The feed is
  public, so tracking links are never shown: a listing links to its clean page or, if the tracking link can't be followed
  (robots.txt is honoured), to a search on that marketplace.
* **Limits.** The marketplace pages are never requested, so a listing may have sold; it drops out after 5 days (`DS_EMAIL_DAYS`).
  Email listings are never market comps. Import costs aren't added, because the emails don't say where an item ships from.

## Being polite
Deal Sniper honours robots.txt (matched per RFC 9309: `*`/`$` wildcards, longest rule wins, as Google and Yahoo! JAPAN document), keeps a 3-second gap per host, uses an identifying user agent with a contact URL and caches responses. It does no login scraping, proxies, captcha solving or fingerprint spoofing. Sources that block bots (Depop, Mercari, Vinted, Facebook, …) are listed as blocked rather than worked around. Public pages are rate-limited per hashed IP address.

## Ending soon: Yahoo! Auctions Japan (`dealsniper/auctions.py`)
* Live auctions are scraped with their end time, current bid, bid count, watchers and any buy-now price. **Ending soon** in the nav opens the feed limited to live auctions (`auction=1`), soonest first (`sort=ends`); both work on every listing surface (feed, watch Leads/Flagged, image search, Saved, `/feed.json`, `/api/search`, gallery + table).
* An auction's `price` is its **estimated final price**, so price filters, flip math, landed cost (duty on the item value) and the Authenticity Engine all use what you'd actually pay. The current bid, the low–high range and the reasoning are shown beside it. The estimate = current bid + a momentum uplift (bids and watchers, log scale; more time left, more room), pulled toward the median of Yahoo's own **closed-auction results** for the watch's query (robots-allowed `closedsearch`, one cached request per query every 6 h, same keyword/lookalike filter as the watch). A buy-now price caps it. Auction scores carry a confidence haircut (0.85 with closed comps, 0.7 without).

## Sold and ended listings (`dealsniper/availability.py`)
An auction disappears the moment it closes. Sold, deleted and closed items are found by re-reading item pages in the
background (robots.txt respected, one request at a time per site): listings in the deal feed about every 2 hours, older ones that
Image Search can still find once a day, and anything you open or have saved right away. They leave the feed, watches and
search; Saved and the deal page label them "Sold", "Ended" or "No longer listed". Admin `/healthz` shows the counts.

## Browser extension (`extension/`)
Scores the listing in the current tab from its title and the price you type, on any site. Install steps are in
`extension/README.md`. It calls `POST /api/appraise` (`dealsniper/appraise.py`; 60 per hour per visitor, stores nothing), which
prices the item from a matching watch's comps, or roughly from at least 5 similar stored US listings, or says there isn't enough
data. It never reads marketplace pages: see `research/EXTENSION_TERMS.md`.

## Deploy
`render.yaml` sets up a free web service running one gunicorn worker with two threads, which fits in 512 MB. The inline poller scans watches on schedule.


## Gender / size filters and image-search sorting
* `platform=<store>` (the **Marketplace** menu, e.g. `Kindal`, `TreFac Style`) works on every listing surface too, and a live search with it asks only that store. The menu lists every scanned store, even one with no deals yet.
* `gender=mens|womens|unisex` (empty = all) and `size=M, L | 42 | US 9` (comma-separated) work on `/`, `/feed.json`, `/watch/<id>` (both tabs), `/search` and `/api/search`. `strict=1` hides listings with no gender info, `unk=1` keeps listings that show no size.
* Gender comes from explicit wording in the title (English, Japanese, Korean) > the platform's department/category (Grailed `department`, Poshmark department, 2nd Street product type) > URL path > women's-only garment words > Grailed default (mens). Men's/Women's include unisex (and unknown, unless `strict`).
* Sizes: letters (XS-3XL, OS), EU/US/IT/JP/UK shoe + clothing sizes and waist sizes; a number counts only when it is a size field or marked as a size in a title (never `$42`, years, season codes). No guessed EU<->US conversions: `US 9` matches `US 9` or a bare `9`.
* `/search` sorts by Match (`sim`), Price, Authenticity (`auth_score`) or Marketplace (`platform`) with `sort=` / `dir=` (form or API) and instantly in the browser; client-side sort and filters never re-run the search.

## Search, price range, saved listings and UI polish
* Typed search (`dealsniper/query.py`): any word order, plurals, synonyms (tee = t-shirt), brand short names (tnf, cdg), Japanese / Korean names, `-word` to leave out, `"exact phrase"`, `OR`. A misspelt word that would find nothing is fixed, and the page says so. Results are good matches first, then **lowest price including estimated shipping**, unless a sort is chosen. The feed searches every scored deal.
* `/search` also takes typed words alone (`hint=`, no photo): all marketplaces plus the stored listings, ranked the same way. `/api/search` with only `hint` does the same (`live=1` for the marketplaces).
* `q=` (matched against the title, brand, seller and marketplace), `min_price=` and `max_price=` work everywhere `gender`/`size` do: `/`, `/feed.json`, `/watch/<id>` (both tabs), `/search` and `/api/search` (and, on `/search`, instantly in the browser without a new request). Invalid or negative prices are ignored, never an error; `min > max` is swapped. Active filters show as removable chips with the result count and a **Clear all** link; every sort, tab and pill link keeps all active parameters.
* **Saved** (`/saved`, ♡ on every card and row): bookmarks live in this browser's `localStorage` (`ds_saved`), no account and no server storage; the header badge shows the count; the page honours the Gallery/Table and Std/Large/XL settings.
* ⤢ opens a quick-zoom photo modal (Esc / click outside closes; the card photo and title still open the listing); broken photos show a "Photo unavailable" tile; `/` focuses the search box; a back-to-top button appears on long pages.
* Starter watches created before the multi-market seeds (Stone Island, Bottega Veneta) get their missing Yahoo! Auctions JP + Rakuma sources through a one-off, never-overwriting backfill (`seeds_v4_jp_sources`).

## Auto-translation (JP/KR -> EN)
`dealsniper/translate.py`: free Google web endpoints (batched, paced, 429 cool-down), glossary fallback, condition dictionary,
in-memory LRU (2,000) + persistent `translations` table. Listings carry `title_en`; a boot-time background thread backfills old
rows (batches of 20, paused during live searches). Settings -> "Auto-translate listings (EN)" (cookie `ds_translate`, `?tr=0|1`).
`DS_TRANSLATE_REMOTE=0` disables the network; `DS_TRANSLATE_BACKFILL=0` disables the backfill thread.
