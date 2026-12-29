"""Listing sources. Each source has a pure parse_* function (tested with saved
fixtures) and a fetch wrapper. Every listing is normalised to the same dict:

platform, id, title, price, shipping, currency, condition, url, image, seller,
location, listed_at, extra
"""
import base64, functools, html as htmlmod, json, os, re, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request

from .fetch import Blocked, get

# ---------------------------------------------------------------- Grailed
# /search and /sold are disallowed in robots.txt and /shop renders client-side,
# so we read designer (and designer/category) pages, which ship listings in
# __NEXT_DATA__, and filter by keywords locally.
_G_COND = {"is_new": "New", "is_gently_used": "Gently used", "is_used": "Used",
           "is_worn": "Worn", "is_not_specified": "Not specified"}


def parse_grailed(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return []
    d = json.loads(m.group(1))
    ir = (((d.get("props") or {}).get("pageProps") or {}).get("serverState") or {}).get("initialResults") or {}
    out, seen = [], set()
    for r in ir.values():
        for h in ((r.get("results") or [{}])[0]).get("hits", []):
            if h.get("sold") or h.get("deleted") or h.get("id") in seen:
                continue
            seen.add(h.get("id"))
            ship = ((h.get("shipping") or {}).get("us") or {})
            img = (h.get("cover_photo") or {}).get("url") or ""
            out.append({
                "platform": "Grailed", "id": f"grailed-{h['id']}",
                "title": f"{h.get('designer_names') or ''} {h.get('title') or ''}".strip(),
                "price": float(h.get("price") or 0),
                "shipping": float(ship.get("amount") or 0) if ship.get("enabled") else None,
                "currency": "USD",
                "condition": _G_COND.get(h.get("condition"), "Not specified"),
                "url": f"https://www.grailed.com/listings/{h['id']}",
                "image": img, "seller": (h.get("user") or {}).get("username") or "",
                "location": h.get("location") or "", "listed_at": h.get("created_at") or "",
                "size": str(h.get("size") or ""), "extra": h.get("category_path") or "",
                "gender": str(h.get("department") or ""),    # 'menswear' | 'womenswear'
            })
    return out


_GRAILED_PATH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/_-]{0,80}$")


def grailed_url(path):
    """'rick-owens/footwear' -> designer page; 'categories/outerwear' -> category page."""
    path = (path or "").strip("/")
    if not _GRAILED_PATH.match(path):
        raise Blocked("invalid Grailed path")
    return "https://www.grailed.com/" + (path if path.startswith("categories/") else "designers/" + path)


def grailed(params, query, timeout=25):
    out = []
    for path in list(params.get("paths") or [])[:3]:
        out += parse_grailed(get(grailed_url(path), timeout=timeout).decode("utf-8", "ignore"))
    return out


# ---------------------------------------------------------------- Poshmark
# /search is disallowed; brand pages accept ?query= and are allowed.
_P_COND = {"nwt": "New with tags", "nwot": "New", "uln": "Like new", "ug": "Gently used",
           "ue": "Used", "uf": "Used (fair)", "ret": "New (boutique)"}


def parse_poshmark(html):
    i = html.find("window.__INITIAL_STATE__")
    if i < 0:
        return []
    s = html[i:]
    s = s[s.index("{"):]
    d, _ = json.JSONDecoder().raw_decode(s)
    out = []
    grid = ((d.get("$_brand") or {}).get("gridData") or {}).get("data") or \
        ((d.get("$_category") or {}).get("gridData") or {}).get("data") or []
    for x in grid:
        if (x.get("inventory") or {}).get("status") not in (None, "available"):
            continue
        pa = x.get("price_amount") or {}
        out.append({
            "platform": "Poshmark", "id": f"poshmark-{x.get('id')}",
            "title": f"{x.get('brand') or ''} {x.get('title') or ''}".strip(),
            "price": float(pa.get("val") or 0), "shipping": None,
            "currency": pa.get("currency_code") or "USD",
            "condition": _P_COND.get(x.get("condition"), "Not specified"),
            "url": f"https://poshmark.com/listing/{x.get('id')}",
            "image": x.get("picture_url") or "", "seller": x.get("creator_username") or "",
            "location": "", "listed_at": x.get("created_at") or "",
            "size": str((x.get("size_obj") or {}).get("display") or x.get("size") or ""),
            "extra": (x.get("description") or "")[:300],
            "gender": str(((x.get("catalog") or {}).get("department_obj") or {}).get("display") or ""),   # Men | Women | Kids
        })
    return out


def poshmark_url(params, query=""):
    """Brand page (params['brand']) or, for any-brand searches, a category page
    (params['category'], e.g. 'Men-Jackets_&_Coats'); both accept ?query= and are robots-allowed."""
    q = {"query": params.get("query") or query, "sort_by": "added_desc"}
    if not q["query"]:
        q.pop("query")
    kind, slug = ("brand", params["brand"]) if params.get("brand") else ("category", params["category"])
    return f"https://poshmark.com/{kind}/" + urllib.parse.quote(slug, safe="_.()'&-") + "?" + urllib.parse.urlencode(q)


def poshmark(params, query, timeout=60):
    # Uncompressed pages (2 MB) stream at ~25 KB/s and get cut off; gzip (in fetch.get) takes ~1 s.
    return parse_poshmark(get(poshmark_url(params, query), timeout=timeout, ttl=600).decode("utf-8", "ignore"))


# ---------------------------------------------------------------- Craigslist
# Search pages ship a no-JS static result list (title, price, area, link).
def parse_craigslist(html, city=""):
    out = []
    for m in re.finditer(r'<li class="cl-static-search-result"[^>]*>(.*?)</li>', html, re.S):
        b = m.group(1)
        u = re.search(r'href="([^"]+)"', b)
        t = re.search(r'<div class="title">(.*?)</div>', b, re.S)
        p = re.search(r'<div class="price">\s*\$([\d,]+)', b)
        loc = re.search(r'<div class="location">\s*(.*?)\s*</div>', b, re.S)
        if not (u and t and p):
            continue
        url = u.group(1)
        out.append({
            "platform": "Craigslist", "id": "cl-" + url.rstrip("/").rsplit("/", 1)[-1],
            "title": htmlmod.unescape(t.group(1).strip()),
            "price": float(p.group(1).replace(",", "")), "shipping": 0.0, "currency": "USD",
            "condition": "Not specified", "url": url, "image": "", "seller": "",
            "location": f"{htmlmod.unescape(loc.group(1).strip()) if loc else ''} ({city})".strip(),
            "listed_at": "", "extra": "local pickup",
        })
    return out


def craigslist(params, query):
    out, seen = [], set()
    for city in params.get("cities", ["newyork"]):
        url = (f"https://www.craigslist.org/search/area/{city}?"
               + urllib.parse.urlencode({"cat": params.get("cat", "sss"), "query": params.get("query") or query}))
        for x in parse_craigslist(get(url).decode("utf-8", "ignore"), city):
            if x["id"] not in seen:
                seen.add(x["id"])
                out.append(x)
    return out


# ---------------------------------------------------------------- Reverb (public API)
def parse_reverb(data):
    out = []
    for l in (data or {}).get("listings", []):
        pr = l.get("price") or {}
        if (l.get("state") or {}).get("slug", "live") != "live" or pr.get("currency", "USD") != "USD":
            continue
        ur = ((l.get("shipping") or {}).get("user_region_rate") or {}).get("rate") or {}
        if not ur:
            for r in (l.get("shipping") or {}).get("rates", []):
                if r.get("region_code") == "US":
                    ur = r.get("rate") or {}
        links = l.get("_links") or {}
        out.append({
            "platform": "Reverb", "id": f"reverb-{l.get('id')}", "title": l.get("title") or "",
            "price": float(pr.get("amount") or 0),
            "shipping": float(ur["amount"]) if ur.get("amount") else None, "currency": "USD",
            "condition": (l.get("condition") or {}).get("display_name") or "Not specified",
            "url": (links.get("web") or {}).get("href") or "",
            "image": (links.get("photo") or {}).get("href") or "",
            "seller": l.get("shop_name") or "", "location": "",
            "listed_at": l.get("published_at") or l.get("created_at") or "",
            "extra": f"{l.get('make') or ''} {l.get('model') or ''}",
        })
    return out


def reverb(params, query):
    q = {"query": params.get("query") or query, "per_page": "50", "ships_to": "US",
         "sort": "published_at|desc"}
    if params.get("condition"):
        q["condition"] = params["condition"]
    body = get("https://api.reverb.com/api/listings?" + urllib.parse.urlencode(q),
               headers={"Accept": "application/hal+json", "Accept-Version": "3.0",
                        "X-Display-Currency": "USD"})
    return parse_reverb(json.loads(body))


# ---------------------------------------------------------------- Yahoo! Auctions Japan
# Search pages are robots-allowed and ship listings in __NEXT_DATA__ (only `p=`: the sort params s1/o1 are
# robots-disallowed, so ordering is done locally). Buy-now / fixed-price items are kept at their price. Live
# auctions are kept too, with their end time, bid count and watchers: dealsniper/auctions.py turns the current bid
# into an estimated final price (bids, time left, and Yahoo's own closed-auction results for the same search), and
# that estimate is the listing's `price` everywhere (filters, flip math, landed cost). Listings are converted
# JPY->USD and are NOT added to the US comp pool; they are scored against it with landed cost.
_JPY = {"rate": None, "ts": 0}


def jpy_usd():
    env = os.environ.get("DS_JPY_USD")
    if env:
        return float(env)
    if _JPY["rate"] and time.time() - _JPY["ts"] < 86400:
        return _JPY["rate"]
    try:
        j = json.loads(get("https://api.frankfurter.app/latest?from=JPY&to=USD", check_robots=False, ttl=86400))
        _JPY.update(rate=float(j["rates"]["USD"]), ts=time.time())
    except Exception:
        _JPY.update(rate=_JPY["rate"] or 0.0064, ts=time.time())
    return _JPY["rate"]


_YJ_COND = {"NEW": "New", "UNUSED": "New", "USED10": "Like new", "USED20": "Gently used",
            "USED40": "Used", "USED60": "Used (fair)", "USED80": "Worn"}


def _yj_items(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return []
    d = json.loads(m.group(1))
    return ((((d.get("props") or {}).get("pageProps") or {}).get("initialState") or {})
            .get("search", {}).get("items", {}).get("listing", {}).get("items")) or []


def _ts(iso):
    """'2026-12-13T21:53:13+09:00' -> epoch seconds (None if missing/unparseable)."""
    import datetime
    try:
        return datetime.datetime.fromisoformat(str(iso)).timestamp()
    except (TypeError, ValueError):
        return None


def _int(v):
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def parse_yahoojp(html, rate):
    out = []
    for it in _yj_items(html):
        fixed = bool(it.get("isFixedPrice"))
        bid_yen = it.get("price") or 0
        bn_yen = it.get("buyNowPrice") or 0
        auction = None
        if fixed:
            yen = bn_yen or bid_yen
        else:   # a live auction (maybe with a buy-now ceiling): price = current bid until auctions.apply() estimates it
            yen = bid_yen or bn_yen
            ends = _ts(it.get("endTime"))
            if ends:
                auction = {"bid": round(bid_yen * rate, 2), "bid_jpy": bid_yen, "bids": _int(it.get("bidCount")),
                           "watchers": _int(it.get("watchCount")), "ends_at": ends,
                           "buy_now": round(bn_yen * rate, 2) if bn_yen else None}
        if not yen:
            continue
        ship_yen = (it.get("buyNowPriceShippingFee") if fixed else it.get("currentPriceShippingFee")) or 0
        out.append({
            "platform": "Yahoo JP", "id": f"yj-{it.get('auctionId')}", "title": it.get("title") or "",
            "price": round(yen * rate, 2), "shipping": round(ship_yen * rate, 2), "currency": "USD",
            "condition": _YJ_COND.get(it.get("itemCondition") or "", "Not specified"),
            "url": f"https://auctions.yahoo.co.jp/jp/auction/{it.get('auctionId')}",
            "image": it.get("imageUrl") or "", "seller": ((it.get("seller") or {}).get("userId") or ""),
            "location": "Japan", "listed_at": it.get("startTime") or "", "size": "",
            "extra": f"JPY {yen:,}" + (f" (current bid, {auction['bids']} bids)" if auction else ""),
            "comp": False, "import": True, "auction": auction,
        })
    return out


def parse_yahoojp_closed(html, rate):
    """Yahoo's closed-auction results (/closedsearch/closedsearch?p=..., robots-allowed): what items actually sold
    for. -> [{title, price (USD), bids, auction (True = competitive auction, False = sold at a fixed/buy-now price),
    ended_at}]"""
    out = []
    for it in _yj_items(html):
        yen = it.get("price") or 0
        if not yen:
            continue
        bids = _int(it.get("bidCount"))
        out.append({"platform": "Yahoo JP", "title": it.get("title") or "", "price": round(yen * rate, 2),
                    "bids": bids, "auction": not it.get("isFixedPrice") and bids >= 2,
                    "ended_at": _ts(it.get("endTime")), "condition": _YJ_COND.get(it.get("itemCondition") or "", "Not specified")})
    return out


def yahoojp(params, query, timeout=25):
    q = params.get("query") or query
    url = "https://auctions.yahoo.co.jp/search/search?" + urllib.parse.urlencode({"p": q})
    return parse_yahoojp(get(url, timeout=timeout).decode("utf-8", "ignore"), jpy_usd())


CLOSED_TTL = int(os.environ.get("DS_YJ_CLOSED_TTL", str(6 * 3600)))   # sold prices move slowly: one request / query / 6 h


def yahoojp_closed(query, timeout=25):
    url = "https://auctions.yahoo.co.jp/closedsearch/closedsearch?" + urllib.parse.urlencode({"p": query})
    return parse_yahoojp_closed(get(url, timeout=timeout, ttl=CLOSED_TTL).decode("utf-8", "ignore"), jpy_usd())


# ---------------------------------------------------------------- shared FX for imports
_FX = {}
_FX_FALLBACK = {"JPY": 0.0064, "KRW": 0.00068, "CAD": 0.71, "GBP": 1.27, "EUR": 1.08, "AUD": 0.65, "CHF": 1.12}


def fx_usd(cur):
    """USD per 1 unit of `cur` (frankfurter.app / ECB, cached a day; env DS_<CUR>_USD overrides)."""
    cur = (cur or "USD").upper()
    if cur == "USD":
        return 1.0
    env = os.environ.get(f"DS_{cur}_USD")
    if env:
        return float(env)
    hit = _FX.get(cur)
    if hit and time.time() - hit[1] < 86400:
        return hit[0]
    try:
        j = json.loads(get(f"https://api.frankfurter.app/latest?from={cur}&to=USD", check_robots=False, ttl=86400))
        rate = float(j["rates"]["USD"])
    except Exception:
        rate = (hit or (_FX_FALLBACK.get(cur, 0),))[0]
    _FX[cur] = (rate, time.time())
    return rate


def brand_filter(items, params):
    """Keyword-search sources return other brands too; params['brand'] (regex, any script)
    keeps only listings that name the brand in the title/extra."""
    pat = (params or {}).get("brand")
    if not pat:
        return items
    rx = re.compile(pat, re.I)
    return [l for l in items if rx.search(f"{l.get('title') or ''} {l.get('extra') or ''}")]


# ---------------------------------------------------------------- Shopify storefront search (2nd STREET USA, VSP)
# Public /search?q=&type=product pages (robots-allowed on both stores). Every Shopify page
# carries `var meta = {"products": [...]}` (id, vendor, type, handle, price in cents of the
# active currency); the photo is the first <img> after the product's link in the grid.
_SHOP_IMG = re.compile(r'<img[^>]+?src="([^"\s]+)"[^>]*?alt="([^"]*)"|<img[^>]+?alt="([^"]*)"[^>]*?src="([^"\s]+)"', re.S)


def _shopify_img(html, handle, words):
    i = html.find("/products/" + handle)
    if i < 0:
        return ""
    m = _SHOP_IMG.search(html, i, i + 6000)
    if not m:
        return ""
    src, alt = htmlmod.unescape(m.group(1) or m.group(4)), htmlmod.unescape(m.group(2) or m.group(3) or "").lower()
    if "/cdn/shop/" not in src or not any(w in alt for w in words if len(w) > 2):
        return ""   # a logo / banner / another product's photo: better no photo than a wrong one
    src = "https:" + src if src.startswith("//") else src
    p = urllib.parse.urlsplit(src.split("#")[0])
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if k not in ("crop", "height", "width")]
    return urllib.parse.urlunsplit(p._replace(query=urllib.parse.urlencode(q + [("width", "400")])))


def parse_shopify_search(html, base, platform, prefix, rate=None):
    """rate: USD per unit of the page's active currency (None = read Shopify.currency, USD -> 1)."""
    m = re.search(r"var meta = (\{.*?\});\s*\n", html)
    if not m:
        return []
    try:
        prods = json.loads(m.group(1)).get("products") or []
    except ValueError:
        return []
    cur = (re.search(r'Shopify\.currency\s*=\s*\{"active":"(\w+)"', html) or [None, "USD"])[1]
    if rate is None:
        rate = 1.0 if cur == "USD" else fx_usd(cur)
    out = []
    for p in prods:
        v = (p.get("variants") or [{}])[0]
        if not p.get("handle") or not v.get("price"):
            continue
        name = (v.get("name") or "").strip()
        vendor = (p.get("vendor") or "").strip()
        title = name if name.lower().startswith(vendor.lower()) else f"{vendor} {name}".strip()
        words = re.findall(r"[a-z0-9]+", f"{vendor} {name}".lower())
        out.append({
            "platform": platform, "id": f"{prefix}-{p.get('id')}", "title": title,
            "price": round(v["price"] / 100 * rate, 2), "shipping": None, "currency": "USD",
            "condition": "Used", "url": f"{base}/products/{p['handle']}",
            "image": _shopify_img(html, p["handle"], words), "seller": platform, "location": "",
            "listed_at": "", "size": "", "extra": (p.get("type") or "")[:120],
        })
    return out


def parse_2ndstreet(html):
    """Titles look like 'Rick Owens/Cargo Pants/46/Cotton/GRY/Mastodon' (brand/type/size/material/colour/notes)."""
    out = parse_shopify_search(html, "https://ec.2ndstreetusa.com", "2nd Street USA", "2nd")
    for l in out:
        parts = [x.strip() for x in l["title"].split("/")]
        if len(parts) >= 3:
            l["size"] = parts[2] if len(parts[2]) <= 12 else ""
            l["title"] = " ".join(x for x in parts if x)
        l["location"] = "US"
        l["seller"] = "2nd STREET USA"
        l["gender"] = l.get("extra") or ""    # product type: "Clothing - Men's Bottoms - Pants"
    return out


def secondstreet(params, query, timeout=25):
    """2nd STREET USA (Japanese chain's US stores; graded, authenticated used designer)."""
    q = {"q": params.get("query") or query, "type": "product", "sort_by": "created-descending"}
    return brand_filter(parse_2ndstreet(get("https://ec.2ndstreetusa.com/search?" + urllib.parse.urlencode(q),
                               timeout=timeout, ttl=600).decode("utf-8", "ignore")), params)


def parse_vsp(html, rate=None):
    out = parse_shopify_search(html, "https://www.vspconsignment.com", "VSP", "vsp", rate)
    for l in out:
        l.update(location="Canada", seller="VSP Consignment", comp=False, landed="ca", **{"import": True})
    return out


def vsp(params, query, timeout=25):
    """VSP Consignment (Calgary; authenticated luxury/designer consignment; ships to the US)."""
    q = {"q": params.get("query") or query, "type": "product", "sort_by": "created-descending"}
    return brand_filter(parse_vsp(get("https://www.vspconsignment.com/search?" + urllib.parse.urlencode(q),
                         timeout=timeout, ttl=600).decode("utf-8", "ignore")), params)


# ---------------------------------------------------------------- more Shopify shops (one connector, one entry each)
# To add a shop: check its robots.txt allows /search, add an entry here, then its trust in scoring.PLATFORM_TRUST and,
# for an import, its origin in shipping.ORIGIN. Everything else (watch form, live search, badges) reads this table.
#   lang: which query it gets ("jp" / "en"); landed: import origin for shipping.py (None = US domestic).
# These are retail-priced shops, so none of them joins the US comp pool.
SHOPIFY_SHOPS = {
    "kindal": {"base": "https://shop.kind.co.jp", "platform": "Kindal", "label": "Kindal (JP)", "region": "JP",
               "location": "Japan", "landed": "jp", "lang": "jp",
               "about": "Kindal (Japanese designer resale chain); JPY->USD; landed cost via a JP proxy; not a US comp."},
    "archivereloaded": {"base": "https://archivereloaded.com", "platform": "Archive Reloaded", "label": "Archive Reloaded (US)",
                        "region": "US", "location": "US", "landed": None, "lang": "en", "shipping": 0.0,
                        "about": "Archive Reloaded (US archive-fashion shop); USD; free US shipping; not a US comp (retail prices)."},
    "marrkt": {"base": "https://www.marrkt.com", "platform": "Marrkt", "label": "Marrkt (UK)", "region": "UK",
               "location": "UK", "landed": "marrkt", "lang": "en",
               "about": "Marrkt (UK pre-owned menswear); GBP->USD; flat GBP 25 DHL, US duties covered by the shop; not a US comp."},
}


def _shop_events(html):
    """{product id: {image, sizes}} from the search event every Shopify storefront embeds for its web pixels.
    Works whatever the theme's grid looks like (lazy-loaded photos, script-rendered cards)."""
    m = re.search(r'"events":("(?:[^"\\]|\\.)*")', html)
    try:
        events = json.loads(json.loads(m.group(1))) if m else []
        found = [v for name, data in events if name == "search_submitted"
                 for v in data["searchResult"]["productVariants"]]
        return {str(v["product"]["id"]): (v.get("image") or {}).get("src") or "" for v in found}
    except (ValueError, KeyError, TypeError):
        return {}


def _shop_products(html):
    """{product id: product} for themes that also print full product JSON (stock, tags, dates), e.g. Kindal."""
    out, dec = {}, json.JSONDecoder()
    for m in re.finditer(r"searchResult\.push\((?=\{)", html):
        try:
            p, _ = dec.raw_decode(html, m.end())
        except ValueError:
            continue
        out[str(p.get("id"))] = p
    return out


def _cdn_img(src, width=400):
    if "/cdn/shop/" not in (src or ""):
        return ""
    src = "https:" + src if src.startswith("//") else src
    return src + ("&" if "?" in src else "?") + f"width={width}"


def parse_shop(key, html):
    shop = SHOPIFY_SHOPS[key]
    images, products = _shop_events(html), _shop_products(html)
    sizes = {}
    m = re.search(r"var meta = (\{.*?\});\s*\n", html)
    try:
        for p in (json.loads(m.group(1)).get("products") or []) if m else []:
            # 'L / Black' -> L; several variants -> every size
            opts = [(v.get("public_title") or "").split(" / ")[0].strip() for v in p.get("variants") or []]
            sizes[str(p.get("id"))] = (", ".join(dict.fromkeys(o for o in opts if o and len(o) <= 12)),
                                       (p.get("variants") or [{}])[0].get("public_title") or "")
    except ValueError:
        return []
    out = []
    for l in parse_shopify_search(html, shop["base"], shop["platform"], key):
        pid = l["id"].split("-", 1)[1]
        p = products.get(pid) or {}
        if p.get("available") is False:
            continue
        size, variant = sizes.get(pid, ("", ""))
        if variant and l["title"].endswith(" - " + variant):
            l["title"] = l["title"][:-len(variant) - 3]
        tags = {str(t).lower() for t in p.get("tags") or []}
        women, men = bool(tags & {"women", "womens", "ladies"}), bool(tags & {"men", "mens"})
        l.update(image=_cdn_img(images.get(pid) or p.get("featured_image")) or l["image"], size=size,
                 location=shop["location"], shipping=shop.get("shipping"), comp=False, listed_at=p.get("created_at") or "",
                 gender="unisex" if women and men else "womens" if women else "mens" if men else "")
        if shop["landed"]:
            l.update(landed=shop["landed"], **{"import": True})
        out.append(l)
    return out


def shopify_shop(key, params, query, timeout=25):
    q = {"q": params.get("query") or query, "type": "product", "sort_by": "created-descending"}
    url = SHOPIFY_SHOPS[key]["base"] + "/search?" + urllib.parse.urlencode(q)
    return brand_filter(parse_shop(key, get(url, timeout=timeout, ttl=600).decode("utf-8", "ignore")), params)


# ---------------------------------------------------------------- TreFac Style (Japan, trefac.jp)
# Treasure Factory's used-fashion shop. Server-rendered list; robots.txt only disallows the login page.
# The brand, item name and colour are in the photo's alt text: 'BRANDブランド）の古着「item name」｜colour'.
def parse_trefac(html, rate):
    out = []
    for b in html.split('<li class="p-itemlist_item">')[1:]:
        url = re.search(r'href="(https://www\.trefac\.jp/store/\d+/c(\d+)/)"', b)
        img = re.search(r'<img (?:data-)?src="(https://www\.trefac\.jp/image/item/[^"]+)"\s+alt="([^"]*)"', b)
        yen = re.search(r'class="p-price2_\w+">\s*[￥¥]([\d,]+)', b)
        if not (url and img and yen) or re.search(r"(?i)>\s*(?:sold ?out|売り切れ|売切れ?|完売)\s*<", b):
            continue
        alt = htmlmod.unescape(img.group(2))
        name = re.search(r"^(.*?)）?の古着「(.*)」", alt)
        if not name:
            continue
        brand = htmlmod.unescape((re.search(r'p-itemlist_brand">(.*?)</p>', b, re.S) or [None, ""])[1]).strip()
        title = re.sub(r"\s+", " ", name.group(2)).strip()
        if brand and brand.lower() not in title.lower():
            title = f"{brand} {title}"
        size = unicodedata.normalize("NFKC", htmlmod.unescape((re.search(r'p-itemlist_size">\s*サイズ[：:](.*?)</p>', b, re.S) or [None, ""])[1]))
        size = re.sub(r"(?i)^\s*size\s*", "", size).strip()
        sex = set(re.findall(r'p-itemlist_sex_item[^>]*>\s*(メンズ|レディース)', b))
        y = int(yen.group(1).replace(",", ""))
        out.append({
            "platform": "TreFac Style", "id": f"trefac-{url.group(2)}", "title": title,
            "price": round(y * rate, 2), "shipping": None, "currency": "USD", "condition": "Not specified",
            "url": url.group(1), "image": re.sub(r"/w\d+/", "/w400/", img.group(1)), "seller": "TreFac Style",
            "location": "Japan", "listed_at": "", "size": "" if "実寸" in size or len(size) > 12 else size,
            "extra": f"JPY {y:,} · {name.group(1)}",
            "gender": "unisex" if len(sex) == 2 else {"メンズ": "mens", "レディース": "womens"}.get(next(iter(sex), ""), ""),
            "comp": False, "import": True, "landed": "jp",
        })
    return out


def trefac(params, query, timeout=25):
    q = (params.get("query") or query or "").strip()
    if not q:
        raise Blocked("TreFac Style needs search words")
    url = "https://www.trefac.jp/store/tcpsb/?" + urllib.parse.urlencode({"srchword": q, "step": 1, "order": "new"})
    return brand_filter(parse_trefac(get(url, timeout=timeout, ttl=600).decode("utf-8", "ignore"), fx_usd("JPY")), params)


# ---------------------------------------------------------------- Rakuma (Rakuten flea market, fril.jp)
# /s?query= is robots-allowed (sort/status/price filters are not, so we use the default
# order). Server-rendered item boxes; JPY -> USD, landed cost like Yahoo JP (proxy).
_RK_BOX = re.compile(r'<div class="item-box">(.*?)(?=<div class="item-box">|$)', re.S)


def parse_rakuma(html, rate):
    out = []
    for m in _RK_BOX.finditer(html):
        b = m.group(1)
        url = re.search(r'href="(https://item\.fril\.jp/[0-9a-f]+)"', b)
        name = re.search(r'class="link_search_title"[^>]*>\s*<span>(.*?)</span>', b, re.S)
        yen = re.search(r'<span data-content="JPY">[^<]*</span><span data-content="(\d+)">', b)
        # 'SOLD OUT' is a ribbon over the photo (item-box__soldout_ribbon), older pages had it in the icon section
        if not (url and name and yen) or "soldout_ribbon" in b or re.search(r"(?i)sold|売り切れ|売切", (re.search(
                r'item-box__icon-section">(.*?)</div>', b, re.S) or [None, ""])[1]):
            continue
        img = re.search(r'data-original="(https://img\.fril\.jp/[^"]+)"', b) or re.search(r'<img src="(https://img\.fril\.jp/[^"]+)"', b)
        ids = re.search(r'data-rat-itemid="(\d+)/(\d+)"', b)
        brand = re.search(r'class="brand-name"[^>]*>(.*?)</a>', b, re.S)
        y = int(yen.group(1))
        out.append({
            "platform": "Rakuma", "id": "rk-" + (ids.group(2) if ids else url.group(1).rsplit("/", 1)[-1]),
            "title": htmlmod.unescape(name.group(1).strip()),
            "price": round(y * rate, 2), "shipping": 0.0, "currency": "USD",   # Rakuma prices include JP shipping
            "condition": "Not specified", "url": url.group(1), "image": img.group(1) if img else "",
            "seller": ids.group(1) if ids else "", "location": "Japan", "listed_at": "", "size": "",
            "extra": f"JPY {y:,}" + (f" · {htmlmod.unescape(brand.group(1).strip())}" if brand else ""),
            "comp": False, "import": True, "landed": "jp",
        })
    return out


def rakuma(params, query, timeout=25):
    q = params.get("query") or query
    return brand_filter(parse_rakuma(get("https://fril.jp/s?" + urllib.parse.urlencode({"query": q}),
                            timeout=timeout, ttl=600).decode("utf-8", "ignore"), fx_usd("JPY")), params)


# ---------------------------------------------------------------- Bunjang Global (Korea)
# globalbunjang.com is Bunjang's official worldwide storefront (USD prices, ships abroad).
# /search is robots-allowed (/api/ is not); results ship as a schema.org ItemList in JSON-LD.
def parse_bunjang(html):
    out = []
    for m in re.finditer(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        if not isinstance(d, dict) or d.get("@type") != "SearchResultsPage":
            continue
        for el in ((d.get("mainEntity") or {}).get("itemListElement") or []):
            it = el.get("item") or {}
            off = it.get("offers") or {}
            if "InStock" not in (off.get("availability") or "InStock"):
                continue
            try:
                price = float(off.get("price") or 0)
            except ValueError:
                continue
            cur = (off.get("priceCurrency") or "USD").upper()
            if cur != "USD":
                price *= fx_usd(cur)
            url = it.get("url") or ""
            pid = url.rstrip("/").rsplit("/", 1)[-1]
            if not (pid and price > 0):
                continue
            img = it.get("image") or ""
            if isinstance(img, list):
                img = img[0] if img else ""
            out.append({
                "platform": "Bunjang", "id": f"bj-{pid}", "title": htmlmod.unescape(it.get("name") or ""),
                "price": round(price, 2), "shipping": None, "currency": "USD", "condition": "Not specified",
                "url": url, "image": img.replace("_w840.", "_w360.") if img else "", "seller": "",
                "location": "Korea", "listed_at": "", "size": "", "extra": "",
                "comp": False, "import": True, "landed": "kr",
            })
    return out


def bunjang(params, query, timeout=25):
    q = params.get("query") or query
    return brand_filter(parse_bunjang(get("https://globalbunjang.com/search?" + urllib.parse.urlencode({"q": q}),
                             timeout=timeout, ttl=600).decode("utf-8", "ignore")), params)


# ---------------------------------------------------------------- eBay (official Browse API)
# Search pages (/sch, /*_kw) are disallowed by robots.txt and the old RSS feed
# returns 403, so eBay only turns on when free Browse API keys are present
# (developer.ebay.com, Production keyset, "Client Credentials" app token; 5,000 calls/day free).
# eBay US is a domestic source: US-located items only, used as market comps like Grailed/Poshmark.
EBAY_API = "https://api.ebay.com"
EBAY_CATEGORY = "11450"        # Clothing, Shoes & Accessories (top level: covers menswear, womenswear, sneakers)
_tok = {"t": None, "exp": 0}
_tok_lock = threading.Lock()
# conditionId -> the app's condition labels (filters.COND_MAP wording)
# (apparel: 1000 new with tags, 1500 new without tags, 1750 new with defects, 2990/3000/3010 pre-owned excellent/good/fair)
_E_COND = {"1000": "New with tags", "1500": "New", "1750": "Flawed", "2750": "Like new", "2990": "Like new",
           "3000": "Used - good", "3010": "Used (fair)", "4000": "Gently used", "5000": "Used - good", "6000": "Used (fair)"}


def ebay_enabled():
    return bool(os.environ.get("EBAY_CLIENT_ID") and os.environ.get("EBAY_CLIENT_SECRET"))


def _ebay_token(timeout=20):
    """Application access token (client-credentials grant), cached until a minute before it expires."""
    with _tok_lock:
        if _tok["t"] and time.time() < _tok["exp"] - 60:
            return _tok["t"]
        cred = base64.b64encode(f"{os.environ['EBAY_CLIENT_ID'].strip()}:{os.environ['EBAY_CLIENT_SECRET'].strip()}"
                                .encode()).decode()
        body = urllib.parse.urlencode({"grant_type": "client_credentials",
                                       "scope": EBAY_API + "/oauth/api_scope"}).encode()
        req = urllib.request.Request(EBAY_API + "/identity/v1/oauth2/token", data=body, headers={
            "Authorization": "Basic " + cred, "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                j = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403):   # wrong/disabled keyset; never retried around
                raise Blocked(f"eBay rejected the API keys (HTTP {e.code}): check EBAY_CLIENT_ID/SECRET are the "
                              "Production keyset and the account-deletion endpoint is verified")
            raise
        _tok.update(t=j["access_token"], exp=time.time() + int(j.get("expires_in", 7200)))
        return _tok["t"]


def _ebay_ship(it):
    """Cheapest stated shipping to the US (0.0 when free), None when it is calculated at checkout."""
    best = None
    for o in it.get("shippingOptions") or []:
        v = (o.get("shippingCost") or {}).get("value")
        if v is None:
            if (o.get("shippingCostType") or "").upper() == "FREE":
                v = 0
            else:
                continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        best = v if best is None else min(best, v)
    return best


def parse_ebay(data):
    out = []
    for it in (data or {}).get("itemSummaries", []):
        opts = set(it.get("buyingOptions") or [])
        if opts and not opts & {"FIXED_PRICE", "BEST_OFFER"}:
            continue                      # auction-only: the shown price is just the current bid
        pr = it.get("price") or {}
        try:
            price = float(pr.get("value") or 0)
        except (TypeError, ValueError):
            continue
        if price <= 0 or (pr.get("currency") or "USD") != "USD":
            continue
        loc = it.get("itemLocation") or {}
        if (loc.get("country") or "US") != "US":
            continue                      # US comps only (the search asks for US-located items too)
        cats = [c.get("categoryName") or "" for c in it.get("categories") or []]
        img = (it.get("image") or {}).get("imageUrl") or ((it.get("thumbnailImages") or [{}])[0].get("imageUrl") or "")
        iid = it.get("legacyItemId") or (it.get("itemId") or "").replace("v1|", "").split("|")[0]
        if not iid:
            continue
        out.append({
            "platform": "eBay", "id": "ebay-" + iid, "title": it.get("title") or "",
            "price": price, "shipping": _ebay_ship(it), "currency": "USD",
            "condition": _E_COND.get(str(it.get("conditionId") or ""), it.get("condition") or "Not specified"),
            "url": (it.get("itemWebUrl") or f"https://www.ebay.com/itm/{iid}").split("?")[0],
            # s-l1600 originals are ~300 KB; s-l500 is plenty for thumbnails, pHash and CLIP
            "image": re.sub(r"/s-l\d+\.", "/s-l500.", img),
            "seller": (it.get("seller") or {}).get("username") or "",
            "location": ", ".join(x for x in (loc.get("city"), loc.get("stateOrProvince")) if x) or "US",
            "listed_at": it.get("itemCreationDate") or "", "size": "",
            "extra": " · ".join(x for x in [" / ".join(cats)] + sorted(opts) if x),
            "gender": " ".join(cats),     # "Men's Shoes" / "Women's Clothing" -> facets.infer_gender
        })
    return out


def ebay_url(params, query=""):
    q = {"q": (params.get("query") or query or "").strip(), "limit": "100", "sort": "newlyListed",
         "category_ids": str(params.get("category_ids") or EBAY_CATEGORY), "filter": "itemLocationCountry:US"}
    return EBAY_API + "/buy/browse/v1/item_summary/search?" + urllib.parse.urlencode(q)


def ebay(params, query, timeout=25):
    if not ebay_enabled():
        raise Blocked("eBay Browse API keys not set yet (add EBAY_CLIENT_ID / EBAY_CLIENT_SECRET)")
    if not (params.get("query") or query or "").strip():
        return []
    zip_ = re.sub(r"\D", "", os.environ.get("DS_EBAY_ZIP", "10001"))[:5] or "10001"
    body = get(ebay_url(params, query), timeout=timeout, ttl=600, check_robots=False, gap=1, headers={
        "Authorization": "Bearer " + _ebay_token(timeout), "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
        "Accept": "application/json",
        # shipping costs are quoted to this location; a generic ZIP, never a visitor's
        "X-EBAY-C-ENDUSERCTX": f"contextualLocation=country=US,zip={zip_}"})
    _count_call()
    return brand_filter(parse_ebay(json.loads(body)), params)


# ---------------------------------------------------------------- eBay international (same free keys)
# eBay UK / Germany / France / Italy through the same Browse API: items located in that country whose sellers
# ship to the US (deliveryCountry:US). Prices are converted to USD; the seller's own stated shipping to the US
# is the international leg of the landed cost (shipping.py), plus US duty. Not US comps (platform "eBay UK" ...).
EBAY_INTL = {"GB": ("EBAY_GB", "eBay UK"), "DE": ("EBAY_DE", "eBay DE"), "FR": ("EBAY_FR", "eBay FR"),
             "IT": ("EBAY_IT", "eBay IT")}
EBAY_INTL_TTL = int(os.environ.get("DS_EBAY_INTL_TTL", "3300"))   # each site at most ~hourly per query (call budget)
_intl_cache = {}                                                  # (site, url) -> (time, parsed items)
_intl_lock = threading.Lock()
_calls = {"day": "", "n": 0}
EBAY_DAILY_CAP = int(os.environ.get("DS_EBAY_DAILY_CAP", "4500"))  # free quota is 5,000 Browse calls a day


def _count_call():
    """Count Browse calls per UTC day; international searches stop (US keeps going) near the free quota."""
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with _intl_lock:
        if _calls["day"] != day:
            _calls.update(day=day, n=0)
        _calls["n"] += 1
        return _calls["n"]


def _usd(money):
    """{'value', 'currency'} -> USD float, or None."""
    if not money or money.get("value") is None:
        return None
    try:
        v = float(money["value"])
    except (TypeError, ValueError):
        return None
    cur = (money.get("currency") or "USD").upper()
    return round(v * fx_usd(cur), 2) if cur != "USD" else v


def parse_ebay_intl(data, site):
    """Items from eBay `site` (GB/DE/FR/IT) located there and shipping to the US, in USD."""
    _, platform = EBAY_INTL[site]
    out = []
    for it in (data or {}).get("itemSummaries", []):
        opts = set(it.get("buyingOptions") or [])
        if opts and not opts & {"FIXED_PRICE", "BEST_OFFER"}:
            continue
        loc = it.get("itemLocation") or {}
        if (loc.get("country") or site) != site:
            continue
        price = _usd(it.get("price"))
        if not price or price <= 0:
            continue
        ship = None
        for o in it.get("shippingOptions") or []:
            v = _usd(o.get("shippingCost"))
            if v is None and (o.get("shippingCostType") or "").upper() == "FREE":
                v = 0.0
            if v is not None:
                ship = v if ship is None else min(ship, v)
        cats = [c.get("categoryName") or "" for c in it.get("categories") or []]
        img = (it.get("image") or {}).get("imageUrl") or ((it.get("thumbnailImages") or [{}])[0].get("imageUrl") or "")
        iid = it.get("legacyItemId") or (it.get("itemId") or "").replace("v1|", "").split("|")[0]
        if not iid:
            continue
        orig = it.get("price") or {}
        out.append({
            "platform": platform, "id": f"ebay{site.lower()}-{iid}", "title": it.get("title") or "",
            "price": price, "shipping": ship,          # seller's stated shipping to the US, USD (None = not stated)
            "currency": "USD",
            "condition": _E_COND.get(str(it.get("conditionId") or ""), it.get("condition") or "Not specified"),
            "url": (it.get("itemWebUrl") or "").split("?")[0] or f"https://www.ebay.com/itm/{iid}",
            "image": re.sub(r"/s-l\d+\.", "/s-l500.", img),
            "seller": (it.get("seller") or {}).get("username") or "",
            "location": ", ".join(x for x in (loc.get("city"), site) if x),
            "listed_at": it.get("itemCreationDate") or "", "size": "",
            "extra": " · ".join(x for x in [f"{orig.get('currency') or ''} {orig.get('value') or ''}".strip(),
                                            " / ".join(cats)] + sorted(opts) if x),
            "gender": " ".join(cats),
            "comp": False, "import": True, "landed": site.lower(),
        })
    return out


def ebay_intl_url(params, query, site):
    q = {"q": (params.get("query") or query or "").strip(), "limit": "50", "sort": "newlyListed",
         "category_ids": str(params.get("category_ids") or EBAY_CATEGORY),
         "filter": f"itemLocationCountry:{site},deliveryCountry:US"}
    return EBAY_API + "/buy/browse/v1/item_summary/search?" + urllib.parse.urlencode(q)


def ebay_intl(params, query, timeout=25):
    """params: {'query', 'brand', 'sites': ['GB', 'DE', 'FR', 'IT']}. One call per site, cached ~an hour."""
    if not ebay_enabled():
        raise Blocked("eBay Browse API keys not set yet (add EBAY_CLIENT_ID / EBAY_CLIENT_SECRET)")
    if not (params.get("query") or query or "").strip():
        return []
    sites = [s.upper() for s in (params.get("sites") or list(EBAY_INTL)) if s.upper() in EBAY_INTL]
    zip_ = re.sub(r"\D", "", os.environ.get("DS_EBAY_ZIP", "10001"))[:5] or "10001"
    deadline = time.time() + timeout
    out, errors = [], []
    for site in sites:
        url = ebay_intl_url(params, query, site)
        with _intl_lock:
            hit = _intl_cache.get(url)
        if hit and time.time() - hit[0] < EBAY_INTL_TTL:
            out += hit[1]
            continue
        left = deadline - time.time()
        if left < 2:
            break
        if _calls["day"] == time.strftime("%Y-%m-%d", time.gmtime()) and _calls["n"] >= EBAY_DAILY_CAP:
            errors.append("daily call budget reached")
            break
        try:
            _count_call()
            body = get(url, timeout=max(2, left), ttl=0, check_robots=False, gap=1, headers={
                "Authorization": "Bearer " + _ebay_token(left), "X-EBAY-C-MARKETPLACE-ID": EBAY_INTL[site][0],
                "Accept": "application/json",
                "X-EBAY-C-ENDUSERCTX": f"contextualLocation=country=US,zip={zip_}"})
            items = parse_ebay_intl(json.loads(body), site)
        except Blocked:
            raise
        except Exception as e:     # one site failing never loses the others
            errors.append(f"{site}: {type(e).__name__}")
            continue
        with _intl_lock:
            _intl_cache[url] = (time.time(), items)
            if len(_intl_cache) > 200:
                for k in sorted(_intl_cache, key=lambda k: _intl_cache[k][0])[:100]:
                    _intl_cache.pop(k, None)
        out += items
    if errors and not out:
        raise RuntimeError("; ".join(errors)[:120])
    return brand_filter(out, params)

# ---------------------------------------------------------------- registry
SOURCES = {"grailed": grailed, "poshmark": poshmark, "yahoojp": yahoojp, "ebay": ebay, "ebay_intl": ebay_intl,
           "secondstreet": secondstreet, "rakuma": rakuma, "bunjang": bunjang, "vsp": vsp,
           "trefac": trefac, **{k: functools.partial(shopify_shop, k) for k in SHOPIFY_SHOPS},
           # not used by the fashion watches, kept for later:
           "craigslist": craigslist, "reverb": reverb}

# Sources a watch may use (form validation) and their display names / regions.
FASHION_SOURCES = ("grailed", "poshmark", "yahoojp", "ebay", "ebay_intl", "secondstreet", "rakuma", "bunjang", "vsp",
                   "trefac", *SHOPIFY_SHOPS)
LABELS = {"grailed": "Grailed", "poshmark": "Poshmark", "yahoojp": "Yahoo! Auctions JP", "ebay": "eBay",
          "ebay_intl": "eBay UK / DE / FR / IT",
          "secondstreet": "2nd Street USA", "rakuma": "Rakuma (JP)", "bunjang": "Bunjang Global (KR)",
          "vsp": "VSP Consignment (CA)", "yahoojp_brand": "Yahoo JP (brand guess)",
          "trefac": "TreFac Style (JP)", **{k: s["label"] for k, s in SHOPIFY_SHOPS.items()}}
# platform name stored on a listing -> region tag shown as a badge
REGION = {"Grailed": "US", "Poshmark": "US", "eBay": "US", "2nd Street USA": "US", "Yahoo JP": "JP",
          "Rakuma": "JP", "Bunjang": "KR", "VSP": "CA", "eBay UK": "UK", "eBay DE": "DE", "eBay FR": "FR", "eBay IT": "IT",
          "TreFac Style": "JP", **{s["platform"]: s["region"] for s in SHOPIFY_SHOPS.values()}}



def scanned_stores():
    """[(platform name, label)] of every store that is scanned, for the store filters."""
    return [(p, p if r == "US" else f"{p} ({r})") for p, r in REGION.items() if not p.startswith("eBay") or ebay_enabled()]


# source key -> platform names its listings carry (a store filter only asks the sources that can answer it)
_SRC_PLATFORMS = {"grailed": ("Grailed",), "poshmark": ("Poshmark",), "yahoojp": ("Yahoo JP",), "yahoojp_brand": ("Yahoo JP",),
                  "ebay": ("eBay",), "ebay_intl": tuple(p for _, p in EBAY_INTL.values()), "secondstreet": ("2nd Street USA",),
                  "rakuma": ("Rakuma",), "bunjang": ("Bunjang",), "vsp": ("VSP",), "trefac": ("TreFac Style",),
                  **{k: (s["platform"],) for k, s in SHOPIFY_SHOPS.items()}}


def queries_for(queries, platform):
    """The live queries that can return listings from `platform` (all of them when no store is chosen)."""
    if not platform:
        return queries
    return {k: v for k, v in queries.items() if platform.lower() in (p.lower() for p in _SRC_PLATFORMS.get(k, ()))}


# Checked live 2026-12-11 from the box; shown in the UI so nobody expects more.
STATUS = {
    "yahoojp": ("live", "Yahoo! Auctions Japan search (robots-allowed): buy-now items, plus live auctions priced at an estimated final price (bids, time left, Yahoo closed-auction results); JPY->USD; scored with landed cost, kept out of the US comp pool."),
    "grailed": ("live", "Designer, designer/category and /categories pages (robots-allowed). /search and /sold are disallowed."),
    "poshmark": ("live", "Brand and category pages with ?query= (robots-allowed), gzip required (uncompressed pages time out). /search is disallowed."),
    "secondstreet": ("live", "2nd STREET USA Shopify store search (/search is robots-allowed): graded, authenticated used designer from the Japanese chain's US stores; USD; US comp."),
    "rakuma": ("live", "Rakuma (Rakuten flea market) /s?query= pages (robots-allowed; sort/status filters are disallowed so default order); JPY->USD; landed cost via a JP proxy; not a US comp."),
    "bunjang": ("live", "Bunjang Global (Korea's biggest resale app, official worldwide storefront) /search JSON-LD (robots-allowed, /api/ is not); USD; landed cost KR->US; not a US comp."),
    "vsp": ("live", "VSP Consignment (Calgary) Shopify search (robots-allowed), authenticated luxury consignment; USD presentment prices; landed cost CA->US; not a US comp."),
    **{k: ("live", "Shopify search (robots-allowed): " + s["about"]) for k, s in SHOPIFY_SHOPS.items()},
    "trefac": ("live", "TreFac Style (JP used-fashion chain) search list (robots-allowed); JPY->USD; landed cost via a JP proxy; not a US comp."),
    "mineandyours": ("blocked", "Mine & Yours (CA) is on Shopify, but it answered HTTP 403 after a handful of slow requests (2026-12-28), so it is left alone."),
    "craigslist": ("live", "Search pages' static result list, any metro, any category (e.g. pta = auto parts)."),
    "reverb": ("live", "Public listings API, no key needed. Best for audio/music electronics."),
    "ebay": ("pending", "Official Browse API (free keys, 5,000 calls/day): US-located Buy It Now / Best Offer items in Clothing, Shoes & Accessories; US comp. Turns on when EBAY_CLIENT_ID/SECRET are set. HTML search is robots-disallowed, RSS returns 403."),
    "ebay_intl": ("pending", "Same free Browse API keys: eBay UK, Germany, France and Italy, items located there that ship to the US; converted to USD; landed cost = the seller's stated US shipping + US duty; not a US comp. Each site is searched at most about hourly per watch to stay inside the free 5,000 calls/day."),
    "depop": ("blocked", "Returns HTTP 403 to automated requests (robots.txt too)."),
    "vestiaire": ("blocked", "/search and /api are robots-disallowed; brand/category pages render client-side."),
    "therealreal": ("blocked", "Returns HTTP 403."),
    "vinted": ("blocked", "US catalog API returns 404 without a logged-in session."),
    "buyee": ("blocked", "Returns HTTP 403 (robots.txt too). Use it only to check out Yahoo JP finds."),
    "mercari_jp": ("blocked", "Results render client-side only (no listings in the HTML)."),
    "facebook": ("blocked", "Marketplace is robots-disallowed and needs a login."),
    "mercari": ("blocked", "Search returns HTTP 403."),
    "swappa": ("blocked", "Search returns HTTP 403."),
    "offerup": ("blocked", "/search is robots-disallowed."),
    "2ndstreet_jp": ("blocked", "2ndstreet.jp returns HTTP 403 (robots.txt too)."),
    "ragtag": ("blocked", "Search returns HTTP 403."),
    "paypay_flea": ("blocked", "PayPay Flea Market results render client-side (no listings in the HTML)."),
    "thredup": ("blocked", "Cloudflare challenge on search."),
    "luxury_garage_sale": ("blocked", "HTTP 403 (robots.txt too)."),
    "shopgoodwill": ("blocked", "Listing pages are robots-disallowed; the search API is an undocumented app backend."),
}
