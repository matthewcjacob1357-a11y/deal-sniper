# Deal Sniper: designer & streetwear resale, with an authenticity gate

Deal Sniper watches public resale listings (Grailed, Poshmark, Yahoo! Auctions Japan; eBay once API keys are added) for designer and streetwear pieces priced under their real market value. It does the fee and import math and alerts you, but only after each listing gets through a five-signal **Authenticity Engine** that quarantines likely fakes and filters noise. Quarantined listings are never used as market comps, so fake rings can't drag the "market price" down.

Everything runs on free tiers: Render free web service, Neon free Postgres (SQLite locally), and the open-source CLIP ViT-B/32 int8 ONNX model.

## Visual search
* **Search by photo** (`/search`, `/api/search`): upload an image or paste an image URL. Matches are ranked by
  `0.70 × CLIP cosine (rescaled) + 0.15 × colour-histogram overlap + 0.15 × perceptual-hash closeness` across every listing indexed in the last 30 days. You can also run an optional live search on Yahoo JP and Poshmark.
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
dsvenv/bin/python -m pytest -q   # 66 tests
dsvenv/bin/python poller.py --once --force --no-alerts
dsvenv/bin/flask --app app run
```
Environment variables: `DATABASE_URL` (Postgres, optional), `DS_ADMIN_PASSWORD`, `DS_SECRET_KEY`, `DS_IP_SALT`, `DS_INLINE_POLLER=1`, `DISCORD_WEBHOOK_URL`, `EBAY_CLIENT_ID`/`EBAY_CLIENT_SECRET`, `DS_DISABLE_CLIP=1`.

## Being polite
Deal Sniper honours robots.txt, keeps a 3-second gap per host, uses an identifying user agent with a contact URL and caches responses. It does no login scraping, proxies, captcha solving or fingerprint spoofing. Sources that block bots (Depop, Mercari, Vinted, Facebook, …) are listed as blocked rather than worked around. Public pages are rate-limited per hashed IP address.

## Deploy
`render.yaml` sets up a free web service running one gunicorn worker with two threads, which fits in 512 MB. The inline poller scans watches on schedule.
