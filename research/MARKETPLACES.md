# Marketplace audit (2026-12-11)

Probed from the box with Deal Sniper's own User-Agent
(`DealSniper/0.1 (+https://github.com/matthewcjacob1357-a11y/deal-sniper; personal resale research)`),
one request per host at a time, robots.txt checked first for every path. Nothing behind a login,
no Cloudflare/captcha bypass, no private tokens, no paid services. Probe scripts:
`/workspace/deal-sniper-tools/probe/` (`probe.py`, `vol.py`) and `/workspace/deal-sniper-tools/staged/matrix.py`.

## Integrated (live)

| Source key | Marketplace | Region | Access (robots-allowed) | Speed | Volume (brand query totals) | Pricing / landed cost |
|---|---|---|---|---|---|---|
| `secondstreet` | **2nd STREET USA** (`ec.2ndstreetusa.com`) | US | Shopify `/search?q=&type=product&sort_by=created-descending` (robots only blocks `/collections/*sort_by*`); listings from the page's `var meta` product JSON + grid photo | 0.6–1.0 s, ~660 KB | Rick Owens 495, Bottega 572, Prada 508, Margiela 407, Acne 330, Stüssy 133, Stone Island 72, Arc'teryx 64, Yohji 65, Mihara 65 | USD, domestic; joins the US comp pool. Trust 0.95 (store-graded, authenticated). |
| `rakuma` | **Rakuma** / Rakuten flea market (`fril.jp`) | JP | `/s?query=` server-rendered item boxes. `sort`, `status`, `min/max`, `brand_id` params are robots-disallowed, so default order only | 1.1–2.1 s, ~380 KB | Rick Owens 29.7k, Margiela 121k, Yohji 77.8k, Acne 37.7k, Arc'teryx 46k, Stone Island 18.2k, Mihara 2.8k | JPY→USD (frankfurter/ECB, daily). Import: **jp** profile (proxy $5 + 3.5% + EMS `import_ship` $35 + duty `import_duty` 15%). Not a comp. Trust 0.82. |
| `bunjang` | **Bunjang Global** (`globalbunjang.com`, Bunjang's official worldwide storefront) | KR | `/search?q=` schema.org `ItemList` JSON-LD (robots allows `/search`; `/api/` is disallowed and not used) | 0.3–0.8 s, ~570 KB | Rick Owens 4.2k, Stone Island 20k, Stüssy 28k, Prada 24.8k, Arc'teryx 9.9k, Acne 6.9k, Margiela 7.7k, Yohji 2.8k, Mihara 2.0k | USD from the page (non-USD converted). Import: **kr** profile (intl shipping $30 + duty). Not a comp. Trust 0.8. Only `InStock` offers kept. |
| `vsp` | **VSP Consignment** (`vspconsignment.com`, Calgary) | CA | Shopify `/search` same as 2nd Street | 0.6–1.8 s, ~670 KB | Rick Owens 475, Bottega 729, Acne 788, Margiela 508, Yohji 33, Stone Island 94 | USD presentment prices (Shopify `currency.active`; other currencies converted). Import: **ca** profile ($25 shipping + duty). Not a comp. Trust 0.95 (authenticated). Used only for known brands. |
| `kindal` | **Kindal** (`shop.kind.co.jp`) | JP | Shared Shopify connector (`SHOPIFY_SHOPS`): `/search?q=&type=product`. Prices from `var meta`, photos from the embedded search event, stock and gender from the page's product JSON | ~1 s | 24 newest per query | JPY→USD, **jp** route. Not a comp. No sizes in search results. Trust 0.95. |
| `archivereloaded` | **Archive Reloaded** (`archivereloaded.com`) | US | Shared Shopify connector | ~0.7 s, 1 MB | Rick Owens 410 | USD, free US shipping (its policy page). Retail prices, so not a comp. Trust 0.9. |
| `marrkt` | **Marrkt** (`marrkt.com`) | UK | Shared Shopify connector | ~0.7 s | Stone Island 24+, Rick Owens 1 | GBP→USD, **marrkt** route: GBP 25 DHL; its storefront says US orders have no taxes, tariffs or duties. Not a comp. Trust 0.93. |
| `trefac` | **TreFac Style** (`trefac.jp`) | JP | `/store/tcpsb/?srchword=&step=1&order=new`, server-rendered list; robots only disallows the login page | 0.6–1.4 s | Rick Owens 158 | JPY→USD, **jp** route (proxy support for this shop not verified). Not a comp. Trust 0.93. |

The last four were checked and added on 2026-12-28.

Search-based sources get a `brand` regex (English/Japanese/Korean) so keyword search can't pull
other brands into a brand watch; Korean `must_include` terms were added to the starter watches
(one-off `seeds_v3_marketplaces` migration, never overwrites a configured source).

## Tested and skipped

| Marketplace | Result | Why skipped |
|---|---|---|
| ShopGoodwill | listing page robots-**disallowed**; buyer API is POST-only app backend | robots + undocumented backend; low designer density |
| Heroine | 200 but redirects to a near-empty page (6 KB), no products | no public inventory |
| Fashionphile | Shopify search works | almost all handbags/accessories, little clothing |
| Rebag | Shopify works | handbags only |
| Yoogi's Closet | 404 on search | bags; no usable search page |
| Noihsaf Bazaar | 200, no `products.json`, no product meta | parseable only via theme HTML; small inventory — candidate |
| SidelineSwap | 200 (Next.js) | sports gear, not designer clothing |
| ThredUp | Cloudflare challenge | Cloudflare |
| Buffalo Exchange (shop) | 404 / no store | no public shop |
| Crossroads Trading | 404 | no online search |
| Round Two | Shopify storefront is password-protected | login wall |
| Luxury Garage Sale | HTTP 403 (robots too) | blocked |
| Linda's Stuff | connection dropped; robots disallows search | robots/blocked |
| Mine & Yours | HTTP 403 | Shopify search answered once, then every page returned "Access denied" after a handful of slow requests (2026-12-28). Not used. |
| Reversible | HTTP 403 | blocked |
| Curtsy | `/b/<brand>` 200 | mostly women's mall brands; low designer volume |
| 1stDibs | 200, 3 MB pages, `/search/` robots-disallowed | robots on search, heavy pages, vintage couture focus |
| Ragtag | HTTP 403 on search | blocked |
| 2nd Street JP | HTTP 403 (robots too) | blocked |
| PayPay Flea Market | 200 but results render client-side | no listings in HTML |
| Mercari JP | client-side only | (known) |
| Rinkan | Cloudflare markers, Nuxt client render | Cloudflare/client-side |
| Bring (`onlineshop.bring-sg.com`) | TLS handshake refused | unreachable to bots |
| Komehyo | HTTP 500 on search | broken search; bags/watches |
| Modescape | 404 | no search endpoint |
| Sellpy | 9 KB JS shell | client-side |
| Beyond Retro | search robots-disallowed; `products.json` dropped | robots |
| Rokit (UK) | Shopify works | vintage basics, few designer pieces |
| Momox Fashion | HTTP 403 | blocked |
| HEWI | Shopify works | mostly handbags |
| Sellier Knightsbridge | Shopify works | handbags |
| Carousell | redirects to carousell.sg, captcha markers | regional / bot wall |
| Wallapop | Next.js shell, client-side | client-side |
| Kleinanzeigen | 200 with results | local pickup marketplace in German; poor fit for shipping arbitrage |
| Subito | 200 (Next.js) | local Italian classifieds; poor fit |
| The Luxury Closet | HTTP 403 (robots too) | blocked |
| Designer Vintage | TLS refused | unreachable |
| Previously known blocked | Depop, Facebook Marketplace, Mercari US, Vestiaire, The RealReal, Vinted | see `dealsniper/sources.py` STATUS |

## Link-only sites ("Also search on" buttons, 2026-12-28)

Search addresses opened once each in a normal browser and seen to show results: eBay, Depop, Vinted (US), Vestiaire,
The RealReal, Mercari US, Facebook Marketplace, Mercari Japan (`status=on_sale` = unsold only) and Yahoo! Flea Market
(formerly PayPay). Deal Sniper only links to them (`dealsniper/elsewhere.py`). 2nd Street JP is left out: its online shop
has been closed for maintenance since 2026-12-21, after unauthorised access.
