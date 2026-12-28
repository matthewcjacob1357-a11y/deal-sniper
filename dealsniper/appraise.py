"""Score one listing a visitor is looking at (the browser extension's /api/appraise).

The extension sends the tab's title and address plus the price the visitor typed. It never reads the marketplace page
(several marketplaces' terms ban that, see research/EXTENSION_TERMS.md), nothing is fetched from the marketplace here
either, and nothing is stored. The market price comes from listings Deal Sniper already has:

  1. a watch for the same item (same brand, passes the watch's must_include / exclude) -> that watch's comp pool
  2. otherwise stored US listings of the same brand and garment that share its model words -> a rough estimate
  3. otherwise no market price: say so instead of guessing.

The photo is not analysed, so the authenticity check covers wording and price only (signals S2-S4)."""
import json, re, time

from . import authenticity, db, filters, product_import, query, scoring, search, shipping, sources, taxonomy, translate

MAX_ROWS, MAX_SIMILAR = 4000, 60      # stored listings read / used for one estimate
MIN_SIMILAR = 5         # fewest look-alike listings that make a market price
ROUGH = 0.7             # confidence multiplier for a price from look-alikes instead of a watch
LANDED = {"JPY": "jp", "KRW": "kr", "CAD": "ca", "GBP": "gb", "EUR": "de"}      # currencies whose import costs the shipping predictor knows
HOSTS = {"grailed.com": "Grailed", "poshmark.com": "Poshmark", "ebay.com": "eBay", "ebay.co.uk": "eBay UK",
         "ebay.de": "eBay DE", "ebay.fr": "eBay FR", "ebay.it": "eBay IT", "depop.com": "Depop", "mercari.com": "Mercari",
         "therealreal.com": "The RealReal", "vestiairecollective.com": "Vestiaire", "vinted.com": "Vinted", "vinted.co.uk": "Vinted",
         "auctions.yahoo.co.jp": "Yahoo JP", "fril.jp": "Rakuma", "globalbunjang.com": "Bunjang",
         "ec.2ndstreetusa.com": "2nd Street USA", "vspconsignment.com": "VSP"}
_FILLER = frozenset("""new nwt nwot bnwt bnib used vintage authentic genuine rare size men mens women womens man woman unisex adult
    condition good great excellent mint worn like brand tags tag with without the and for in of by from fits fit sz us eu uk it fr jp
    made italy japan archive season runway sale free shipping xs small medium large xl xxl xxs""".split())


class AppraiseError(ValueError):
    pass


def _s(v, n):
    return re.sub(r"\s+", " ", v).strip()[:n] if isinstance(v, str) else ""


def _host(url):
    m = re.match(r"https?://([^/:?#@]+)", url)
    return re.sub(r"^www\.", "", m.group(1).lower()) if m else ""


def platform_of(url):
    host = _host(url)
    for h, name in HOSTS.items():
        if host == h or host.endswith("." + h):
            return name
    return host or "Unknown"


def stored_url(url):
    """The URL Deal Sniper's scrapers store for the same listing page (marketplaces add title slugs and tracking args)."""
    for rx, out in ((r"grailed\.com/listings/(\d+)", "https://www.grailed.com/listings/{}"),
                    (r"poshmark\.com/listing/(?:[^/?#]*-)?([0-9a-f]{24})\b", "https://poshmark.com/listing/{}"),
                    (r"ebay\.(com|co\.uk|de|fr|it)/itm/(?:[^/?#]+/)?(\d+)", "https://www.ebay.{}/itm/{}"),
                    (r"auctions\.yahoo\.co\.jp/jp/auction/(\w+)", "https://auctions.yahoo.co.jp/jp/auction/{}")):
        m = re.search(rx, url)
        if m:
            return out.format(*m.groups())
    return re.split(r"[?#]", url)[0]


def to_listing(j):
    """Validated listing dict (USD) from the extension's JSON. Raises AppraiseError with a message for the visitor."""
    url, title = _s(j.get("url"), 1000), _s(j.get("title"), 200)
    if not title:
        raise AppraiseError("Type the item's name and try again.")
    price, cur = product_import.parse_price(j.get("price")), (_s(j.get("currency"), 3) or "USD").upper()
    if not price or price > 1e9:
        raise AppraiseError("Type the asking price and try again.")
    if not re.fullmatch("[A-Z]{3}", cur):
        raise AppraiseError("That currency isn't recognised. Use a three-letter code such as USD.")
    rate = sources.fx_usd(cur) if cur in ("USD", *sources._FX_FALLBACK) else product_import.to_usd(1000.0, cur)[1]
    if not rate:
        raise AppraiseError(f"Couldn't convert {cur} to US dollars right now.")
    brand, ship = _s(j.get("brand"), 60), product_import.parse_price(j.get("shipping"))
    l = {"id": "ext:" + url[:200], "platform": platform_of(url), "title": title, "price": round(price * rate, 2),
         "shipping": round(ship * rate, 2) if ship else (0.0 if j.get("shipping") in (0, "0") else None),
         "size": _s(j.get("size"), 40), "url": url, "image": "", "seller": "", "extra": brand,
         "asked": {"price": price, "currency": cur}, "currency": cur}
    if l["price"] <= 0:
        raise AppraiseError("Type the asking price and try again.")
    l["condition"] = filters.parse_condition(title, _s(j.get("condition"), 40) or "Not specified")
    if cur in LANDED and shipping.origin_of(l) == "us":
        l["landed"] = LANDED[cur]
    if shipping.origin_of(l) != "us":
        l["import"] = True
    l["title_en"] = title
    if translate.needs_translation(title):
        translate.annotate([l], timeout=4)
    return l


def brand_of(l):
    text = f"{l.get('extra') or ''} {l['title']} {l.get('title_en') or ''}"
    return taxonomy.find_brand(text) or next((b for b, v in taxonomy.BRANDS.items() if v[3] in text and b not in query._JP_AMBIGUOUS), None)


def watch_brand(w):
    return taxonomy.find_brand(w.get("name")) or \
        taxonomy.find_brand(((w.get("sources") or {}).get("poshmark") or {}).get("brand", "").replace("_", " "))


def watch_for(l, brand, watches):
    """Watches about this very item. A watch without must_include covers a whole brand, too broad for a price."""
    out, text = [], f"{l['title']} {l.get('title_en') or ''}"
    for w in watches:
        if not (w.get("must_include") or "").strip() or not filters.matches_terms(text, w["must_include"]):
            continue
        if any(neg in text.lower() for neg in filters._terms(w.get("exclude"))):
            continue
        wb = watch_brand(w)
        if (wb == brand) if wb else (w.get("query") and query.matches(text, w["query"])):
            out.append(w)
    return out


def model_words(title, brand):
    """The words that say which item it is: no brand, garment, colour, size or sales words."""
    drop = set(_FILLER)
    for t in search.brand_terms(brand):
        drop |= set(query.norm(t).split())
    for v in (*taxonomy.CATEGORIES.values(), *taxonomy.COLORS.values()):
        drop |= set(query.norm(v[1]).split())
    words = (query.singular(t) for t in query.norm(title).split() if t not in drop)
    return {t for t in words if t not in drop and len(t) > 2 and not t.isdigit()}


def similar(l, brand, watches, c, now):
    """Stored US listings of the same brand and garment sharing the item's model words: clean comps, plus ones a watch
    dropped only for being a different item."""
    title = l.get("title_en") or l["title"]
    cat, words = taxonomy.find_category(title), model_words(title, brand)
    if not brand or not words:
        return []
    need, terms = min(2, len(words)), search.brand_terms(brand)
    ours = [w["id"] for w in watches if watch_brand(w) == brand]
    named = ["LOWER(title) LIKE ?"] * len(terms) + ([f"watch_id IN ({','.join('?' * len(ours))})"] if ours else [])
    rows = c.execute("SELECT watch_id, id, platform, title, title_en, price, url FROM listings WHERE last_seen>=? "
                     f"AND (comp=1 OR (verdict=? AND reason='not the item')) AND ({' OR '.join(named)}) ORDER BY last_seen DESC LIMIT ?",
                     (now - 30 * 86400, authenticity.NOISE, *(f"%{t}%" for t in terms), *ours, MAX_ROWS)).fetchall()
    out, seen = [], set()
    for r in rows:
        if r["id"] in seen or shipping.origin_of(r) != "us" or r["url"] == l["stored"]:
            continue
        t = r.get("title_en") or r["title"] or ""
        if r["watch_id"] not in ours and not any(x in taxonomy.norm(t) for x in terms):
            continue
        if len(words & {query.singular(x) for x in query.norm(t).split()}) < need or taxonomy.find_category(t) != cat:
            continue
        if filters.is_fake(t) or filters.ACCESSORY.search(t) or filters.BROKEN.search(t):
            continue
        why = c.execute("SELECT reasons FROM listings WHERE watch_id=? AND id=?", (r["watch_id"], r["id"])).fetchone()["reasons"]
        if any(x["impact"] < 0 and x["signal"] in authenticity.FAKE_PATTERN for x in json.loads(why or "[]")):
            continue
        seen.add(r["id"])
        out.append(r)
        if len(out) == MAX_SIMILAR:
            break
    return out


def verdict_label(m, auth, noise):
    """(code, headline) shown at the top of the popup."""
    if auth["verdict"] == authenticity.QUARANTINE:
        return "fake", "Likely fake"
    if noise:
        return "skip", "Not a comparable item"
    if not m.get("market"):
        return "unknown", "Not enough price data"
    d, net = m["discount"], m["net_profit"]
    if d >= 0.25 and net >= 25:
        return ("careful", "Cheap, but check authenticity") if auth["verdict"] == authenticity.REVIEW else ("good", "Good deal")
    if d >= 0.05:
        return "ok", "A little under market"
    return ("fair", "Around market price") if d >= -0.10 else ("over", "Above market price")


def appraise(j, now=None):
    now = now or time.time()
    l = to_listing(j)
    l["stored"] = stored_url(l["url"])
    brand, watches, notes = brand_of(l), db.get_watches(), []
    text_l = {**l, "title_en": l.get("title_en") or ""}
    with db.conn() as c:
        known = c.execute("SELECT auth_score, verdict, reasons FROM listings WHERE url=? AND verdict<>? ORDER BY last_seen DESC LIMIT 1",
                          (l["stored"], authenticity.NOISE)).fetchone() if l["stored"] else None
        best = None
        for w in watch_for(l, brand, watches):
            own = [r["id"] for r in c.execute("SELECT id FROM listings WHERE watch_id=? AND url=?", (w["id"], l["stored"]))]
            pool = scoring.comp_pool([r for r in db.comp_rows(c, w["id"]) if r["id"] not in own], w)
            if best is None or len(pool) > len(best[1]):
                best = (w, pool)
        basis, w, pool = ("watch", *best) if best and (len(best[1]) >= MIN_SIMILAR or best[0].get("market_override")) else (None, None, [])
        if not basis:
            rows = similar(l, brand, watches, c, now)
            if len(rows) >= MIN_SIMILAR:
                basis, pool = "similar", [r["price"] for r in rows]
    w = w or {"resell_platform": "grailed", "ask_to_sale": 0.85}
    base = scoring.baseline(pool, w.get("ask_to_sale"))
    ok, reason = filters.classify(text_l, {})
    l["text_reason"] = "" if ok else reason
    auth = authenticity.assess([l], w, comp_prices=pool, market=base.get("ask_median"))[l["id"]]
    reasons = [r for r in auth["reasons"] if r["signal"] != "photo"]
    photo = bool(known)
    if known and not reason.startswith("replica"):      # already scanned, photo included: keep the more suspicious result
        if (known["auth_score"] or 0) <= auth["score"] or known["verdict"] == authenticity.QUARANTINE:
            auth = {**auth, "score": known["auth_score"], "verdict": known["verdict"]}
            reasons = json.loads(known["reasons"] or "[]")
    noise = auth["noise"]
    m = {} if noise else scoring.score(l, base, w, w.get("market_override"))
    if m.get("market"):
        k = (0.5 + auth["score"] / 200) * (ROUGH if basis == "similar" else 1)
        m["score"], m["confidence"] = round(m["score"] * k, 1), round(m["confidence"] * k, 3)
    else:
        m = {}
    if basis == "similar" and m:
        notes.append("Rough estimate from similar listings, not an exact match.")
    if m and l["currency"] not in ("USD", *LANDED):
        notes.append(f"Import shipping, duty and tax from outside the US aren't included ({l['currency']} listing).")
    elif m and l["shipping"] is None and not l.get("import"):
        notes.append(f"No shipping cost was entered, so ${float(w.get('default_ship_in') or 15):,.0f} is assumed.")
    if l["platform"] == "Yahoo JP" or l["platform"].startswith("eBay"):
        notes.append("If this is a live auction, the price is the current bid and will probably rise.")
    notes.append("Deal Sniper has checked this listing's photo." if photo else "The photo wasn't checked, only the wording and price.")
    code, head = verdict_label(m, auth, noise)
    if code == "skip":
        notes.insert(0, f"Skipped: {noise}.")
    return {"code": code, "headline": head, "title": l["title"], "title_en": l["title_en"] if l["title_en"] != l["title"] else "",
            "platform": l["platform"], "price": l["price"], "asked": l["asked"], "condition": l["condition"], "brand": brand,
            "score": m.get("score"), "math": m, "comps": base["n"] if m else 0, "basis": basis if m else None,
            "range": [base["q1"], base["q3"]] if m and base["n"] else None,
            "watch": {"id": w["id"], "name": w["name"]} if basis == "watch" else None,
            "sell_on": scoring.FEES[m["sell_on"]]["label"].split(" (")[0] if m else None,
            "auth": {"verdict": auth["verdict"], "score": auth["score"], "photo_checked": photo,
                     "reasons": [{"label": r["label"], "impact": r["impact"]} for r in reasons]},
            "notes": notes}
