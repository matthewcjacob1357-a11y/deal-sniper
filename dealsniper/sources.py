"""Listing sources. Each source has a pure parse_* function (tested with saved
fixtures) and a fetch wrapper. Every listing is normalised to the same dict:

platform, id, title, price, shipping, currency, condition, url, image, seller,
location, listed_at, extra
"""
import base64, html as htmlmod, json, os, re, time, urllib.parse, urllib.request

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
            })
    return out


def grailed_url(path):
    """'rick-owens/footwear' -> designer page; 'categories/outerwear' -> category page."""
    path = path.strip("/")
    return "https://www.grailed.com/" + (path if path.startswith("categories/") else "designers/" + path)


def grailed(params, query, timeout=25):
    out = []
    for path in params.get("paths", []):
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
# Search pages are robots-allowed and ship listings in __NEXT_DATA__. Only
# buy-now / fixed-price items are kept (a live auction's current bid is not a
# price). Listings are converted JPY->USD and are NOT added to the US comp pool;
# they are scored against it with landed cost (proxy fee + intl shipping + duty).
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


def parse_yahoojp(html, rate):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return []
    d = json.loads(m.group(1))
    items = ((((d.get("props") or {}).get("pageProps") or {}).get("initialState") or {})
             .get("search", {}).get("items", {}).get("listing", {}).get("items")) or []
    out = []
    for it in items:
        yen = it.get("buyNowPrice") or (it.get("price") if it.get("isFixedPrice") else 0)
        if not yen:
            continue
        ship_yen = it.get("buyNowPriceShippingFee") or 0
        out.append({
            "platform": "Yahoo JP", "id": f"yj-{it.get('auctionId')}", "title": it.get("title") or "",
            "price": round(yen * rate, 2), "shipping": round(ship_yen * rate, 2), "currency": "USD",
            "condition": _YJ_COND.get(it.get("itemCondition") or "", "Not specified"),
            "url": f"https://auctions.yahoo.co.jp/jp/auction/{it.get('auctionId')}",
            "image": it.get("imageUrl") or "", "seller": ((it.get("seller") or {}).get("userId") or ""),
            "location": "Japan", "listed_at": it.get("startTime") or "", "size": "",
            "extra": f"JPY {yen:,}", "comp": False, "import": True,
        })
    return out


def yahoojp(params, query, timeout=25):
    q = params.get("query") or query
    url = "https://auctions.yahoo.co.jp/search/search?" + urllib.parse.urlencode({"p": q, "s1": "new", "o1": "d"})
    return parse_yahoojp(get(url, timeout=timeout).decode("utf-8", "ignore"), jpy_usd())


# ---------------------------------------------------------------- eBay (official Browse API)
# Search pages (/sch, /*_kw) are disallowed by robots.txt and the old RSS feed
# returns 403, so eBay only turns on when free Browse API keys are present.
_tok = {"t": None, "exp": 0}


def ebay_enabled():
    return bool(os.environ.get("EBAY_CLIENT_ID") and os.environ.get("EBAY_CLIENT_SECRET"))


def _ebay_token():
    if _tok["t"] and time.time() < _tok["exp"] - 60:
        return _tok["t"]
    cred = base64.b64encode(f"{os.environ['EBAY_CLIENT_ID']}:{os.environ['EBAY_CLIENT_SECRET']}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "client_credentials",
                                   "scope": "https://api.ebay.com/oauth/api_scope"}).encode()
    req = urllib.request.Request("https://api.ebay.com/identity/v1/oauth2/token", data=body, headers={
        "Authorization": "Basic " + cred, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=20) as r:
        j = json.load(r)
    _tok.update(t=j["access_token"], exp=time.time() + int(j.get("expires_in", 7200)))
    return _tok["t"]


def parse_ebay(data):
    out = []
    for it in (data or {}).get("itemSummaries", []):
        ship = ((it.get("shippingOptions") or [{}])[0].get("shippingCost") or {}).get("value")
        out.append({
            "platform": "eBay", "id": "ebay-" + (it.get("itemId") or ""), "title": it.get("title") or "",
            "price": float((it.get("price") or {}).get("value") or 0),
            "shipping": float(ship) if ship is not None else None,
            "currency": (it.get("price") or {}).get("currency") or "USD",
            "condition": it.get("condition") or "Not specified", "url": it.get("itemWebUrl") or "",
            "image": (it.get("image") or {}).get("imageUrl") or "",
            "seller": (it.get("seller") or {}).get("username") or "",
            "location": ((it.get("itemLocation") or {}).get("postalCode") or ""),
            "listed_at": it.get("itemCreationDate") or "", "size": "",
            "extra": " ".join(it.get("buyingOptions") or []),
        })
    return out


def ebay(params, query):
    if not ebay_enabled():
        raise Blocked("eBay Browse API keys not set yet (developer account pending approval)")
    q = {"q": params.get("query") or query, "limit": "100", "sort": "newlyListed",
         "filter": "buyingOptions:{FIXED_PRICE|BEST_OFFER},priceCurrency:USD"}
    if params.get("category_ids"):
        q["category_ids"] = params["category_ids"]
    body = get("https://api.ebay.com/buy/browse/v1/item_summary/search?" + urllib.parse.urlencode(q),
               headers={"Authorization": "Bearer " + _ebay_token(), "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"},
               check_robots=False)
    return parse_ebay(json.loads(body))


# ---------------------------------------------------------------- registry
SOURCES = {"grailed": grailed, "poshmark": poshmark, "yahoojp": yahoojp, "ebay": ebay,
           # not used by the fashion watches, kept for later:
           "craigslist": craigslist, "reverb": reverb}

# Checked live 2026-12-11 from the box; shown in the UI so nobody expects more.
STATUS = {
    "yahoojp": ("live", "Yahoo! Auctions Japan search (robots-allowed), buy-now items only; JPY->USD; scored with landed cost, kept out of the US comp pool."),
    "grailed": ("live", "Designer, designer/category and /categories pages (robots-allowed). /search and /sold are disallowed."),
    "poshmark": ("live", "Brand and category pages with ?query= (robots-allowed), gzip required (uncompressed pages time out). /search is disallowed."),
    "craigslist": ("live", "Search pages' static result list, any metro, any category (e.g. pta = auto parts)."),
    "reverb": ("live", "Public listings API, no key needed. Best for audio/music electronics."),
    "ebay": ("pending", "Official Browse API; turns on when EBAY_CLIENT_ID/SECRET are set. HTML search is robots-disallowed, RSS returns 403."),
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
}
