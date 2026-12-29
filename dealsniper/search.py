"""Visual search (upload / image URL / product page) and watch reference images.

Two layers:
* indexed: every listing the watches have analysed in the last 30 days (instant);
* typed search (no photo): the same marketplaces and stored listings, ranked by how well the title matches the words
  (query.py); no photo is downloaded and CLIP is never loaded;
* live marketplace search (any clothing item): the photo is zero-shot tagged with
  precomputed CLIP text embeddings (tagger), an optional brand/keyword hint overrides the
  tags, and Grailed / Poshmark / Yahoo! Auctions Japan / 2nd Street USA / Rakuma / Bunjang
  Global / VSP are queried politely in parallel.
  At most LIVE_MAX thumbnails are fetched and embedded, then everything is reranked by
  visual similarity (+ a small category-agreement bonus) within a hard time budget."""
import json, re, secrets, threading, time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout, as_completed, wait

import numpy as np

from . import auctions, authenticity, availability, db, facets, filters, images, memory, product_import as pi, query, scan, shipping, sorting, tagger, taxonomy, translate, vision
from .fetch import Blocked
from .sources import SHOPIFY_SHOPS, SOURCES, ebay_enabled, queries_for

LIVE_MAX = 24            # thumbnails embedded per live search
LIVE_PER_SOURCE = 14
SOURCE_BUDGET = 12.0     # seconds for listing pages
TOTAL_BUDGET = 20.0      # seconds for the whole live search (gunicorn timeout is 120)
LIVE_IMG_GAP = 0.25      # seconds between thumbnail requests to the same image CDN
BRAND_ROUTE_P = 0.6      # photo-only: route by detected brand only when CLIP is this sure
_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="live")
LIVE_LOCK = threading.BoundedSemaphore(1)   # one live search at a time on the 512 MB instance


class SearchError(Exception):
    """Message is safe to show."""


def fetch_user_image(url):
    """Fetch an image URL a visitor pasted: public hosts only, every redirect re-checked,
    robots.txt respected, 6 MB cap. Raises SearchError with a friendly message."""
    url = (url or "").strip()
    if not url:
        raise SearchError("Paste an image link or upload a photo.")
    if "://" not in url:
        url = "https://" + url
    try:
        if not pi.robots_allows(url):
            raise SearchError("That site's robots.txt doesn't allow automated fetching of this image.")
        status, final, headers, body = pi._http(url, "image/avif,image/webp,image/jpeg,image/*", vision.MAX_BYTES)
    except pi.ImportError_ as e:
        raise SearchError(str(e))
    if status in (401, 403, 429):
        raise SearchError(f"The image host refused the request (HTTP {status}).")
    if status >= 400:
        raise SearchError(f"Couldn't load that image (HTTP {status}).")
    if not (headers.get("Content-Type") or "").startswith("image/") and body[:4] not in (b"\xff\xd8\xff\xe0", b"\x89PNG", b"RIFF", b"GIF8") and body[:3] != b"\xff\xd8\xff":
        raise SearchError("That link isn't an image. Right-click the photo and copy the image address.")
    return body


def query_features(upload=None, url=None):
    data = upload if upload else fetch_user_image(url)
    try:
        return vision.features(data)
    except vision.ImageError as e:
        raise SearchError(str(e))
    except MemoryError:
        raise SearchError("The free server is short on memory right now; try again in a minute.")
    except Exception:
        raise SearchError("Couldn't read that image (use a JPEG, PNG or WebP under 6 MB).")


_IMG_EXT = re.compile(r"\.(jpe?g|png|webp|gif|avif)(\?|$)", re.I)


def looks_like_image_url(url):
    u = (url or "").lower()
    return bool(_IMG_EXT.search(u)) or any(h in u for h in ("cloudfront.net/posts", "media-assets.grailed", "auctions.c.yimg.jp",
                                                           "images.", "/image/", "cdn.shopify.com/s/files"))


def resolve_query(upload=None, url=None):
    """Photo upload, direct image link, or an official product page link.
    Returns (features, product dict or None, image url or None)."""
    url = (url or "").strip()
    if upload:
        return query_features(upload=upload), None, None
    if not url:
        raise SearchError("Upload a photo or paste an image / product page link.")
    if looks_like_image_url(url):
        try:
            return query_features(url=url), None, url
        except SearchError as e:
            if "isn't an image" not in str(e):
                raise
    try:
        prod = pi.import_url(url)
    except pi.ImportError_ as e:
        raise SearchError(f"Couldn't read that link as an image or a product page: {e}")
    errs = []
    for img in (prod.get("images") or [])[:3]:
        try:
            return query_features(url=img), prod, img
        except SearchError as e:
            errs.append(str(e))
    raise SearchError("Found the product page but couldn't load its photo" + (f" ({errs[0]})" if errs else "") + ".")


def indexed_candidates(days=30, include_quarantined=False):
    since = time.time() - days * 86400
    q = ("SELECT l.watch_id, l.id, l.platform, l.title, l.price, l.condition, l.size, l.url, l.image, l.seller, "
         "l.verdict, l.auth_score, l.reasons, l.score, l.gender, l.title_en, l.auction, l.location, i.emb, i.phash, i.dhash, i.color "
         "FROM listings l JOIN images i ON i.url = l.image WHERE l.last_seen >= ? AND " + availability.live_sql("l."))
    with db.conn() as c:
        rows = c.execute(q, (since,)).fetchall()
    best = {}
    for r in rows:
        if r["verdict"] == "Filtered: Noise" or (not include_quarantined and r["verdict"] == "Quarantined: Likely Fake"):
            continue
        if r["id"] not in best or (r["score"] or 0) > (best[r["id"]]["score"] or 0):
            best[r["id"]] = r
    out = []
    for r in best.values():
        r["emb"] = vision.from_bytes(r["emb"])
        r["color"] = json.loads(r["color"] or "null")
        r["reasons"] = json.loads(r["reasons"] or "[]")
        r["auction"] = json.loads(r["auction"]) if r.get("auction") else None
        out.append(r)
    return auctions.annotate(out)


# ------------------------------------------------------------------ live marketplace search
def brand_regex(info):
    """Regex naming a resolved brand in English (name + aliases) or Japanese, for keyword-search sources."""
    if not info or not info.get("brand"):
        return ""
    names = [info["brand"]] + list(taxonomy.BRANDS.get(info["brand"], ([],))[0]) + [info.get("jp") or ""]
    return "|".join(dict.fromkeys(re.escape(n.lower()).replace(r"\ ", " ?") for n in names if n))


def plan_live(tags=None, hint="", product=None):
    """Decide what to search for. Text (hint / product page) beats the photo tags.
    Returns {brand, brand_info, brand_source, category, color, keywords, queries, detected, suggest}."""
    tags = tags or {}
    hint = query.plain((hint or "").strip()[:80])     # -exclusions and operators only rank / filter results
    text = " ".join(x for x in (hint, (product or {}).get("name") or "") if x)
    brand_name, brand_src = None, None
    if hint and taxonomy.find_brand(hint):
        brand_name, brand_src = taxonomy.find_brand(hint), "hint"
    elif product and (product.get("brand") or taxonomy.find_brand(product.get("name") or "")):
        brand_name, brand_src = taxonomy.find_brand(product.get("brand") or "") or taxonomy.find_brand(product.get("name") or "") \
            or product.get("brand"), "product page"
    elif tags.get("brand") and (tags.get("brand_p") or 0) >= BRAND_ROUTE_P:
        brand_name, brand_src = tags["brand"], "photo"
    info = taxonomy.resolve_brand(brand_name) if brand_name else None
    cat = taxonomy.find_category(text) if text else None
    cat_src = "text" if cat else None
    if not cat and tags.get("category"):
        cat, cat_src = tags["category"], "photo"
    color = tags.get("color") if not hint else None
    cdef = taxonomy.CATEGORIES.get(cat) if cat else None
    # free-text keywords left after removing the brand words (e.g. "shadow project", "8 ball")
    kw = taxonomy.norm(hint)
    if info:
        for a in [info["brand"]] + list(taxonomy.BRANDS.get(info["brand"], ([],))[0]):
            if a in taxonomy.MODEL_ALIASES:      # 'geobasket' means Rick Owens, but the word still has to be searched
                continue
            kw = re.sub(r"(?<!\w)" + re.escape(taxonomy.norm(a)) + r"(?!\w)", " ", kw)
    kw = re.sub(r"\s+", " ", kw).strip()
    en_cat = cdef[1] if cdef else ""
    col_en = taxonomy.COLORS.get(color or "", (0, "", ""))[1]
    col_jp = taxonomy.COLORS.get(color or "", (0, "", ""))[2]
    keywords = kw or en_cat
    q_en = " ".join(x for x in ((info or {}).get("brand"), keywords) if x).strip()
    kw_jp = kw
    for w in (en_cat.split() if cdef else []):
        kw_jp = re.sub(r"(?<!\w)" + re.escape(w) + r"s?(?!\w)", " ", kw_jp)
    for w, jp in query.MODELS_JP.items():
        kw_jp = re.sub(r"(?<!\w)" + re.escape(w) + r"(?!\w)", jp, kw_jp)
    kw_jp = re.sub(r"\s+", " ", kw_jp).strip()
    jp_parts = [(info or {}).get("jp") or "", kw_jp, cdef[2] if cdef else ""]
    if not info and col_jp:
        jp_parts.insert(0, col_jp)
    q_jp = " ".join(dict.fromkeys(x for x in jp_parts if x)).strip() or q_en
    queries = {}
    if info:
        gpath = info["grailed"] + (f"/{cdef[3]}" if cdef else "")
        queries["grailed"] = {"paths": [gpath]}
        queries["poshmark"] = {"brand": info["poshmark"], "query": keywords}
    elif cdef:
        queries["grailed"] = {"paths": [f"categories/{cdef[3]}"]}
        queries["poshmark"] = {"category": cdef[4], "query": " ".join(x for x in (col_en, keywords) if x)}
    if q_jp:
        queries["yahoojp"] = {"query": q_jp}
    # v3 marketplaces: 2nd Street USA (US) and Bunjang Global (KR) take English queries,
    # Rakuma (JP) the Japanese one, VSP (CA luxury consignment) only when a brand is known.
    brx = brand_regex(info)
    if q_en:
        queries["secondstreet"] = {"query": q_en, **({"brand": brx} if brx else {})}
        queries["bunjang"] = {"query": q_en}     # Korean titles: rely on Bunjang's own matching + visual rerank
    if q_jp:
        queries["rakuma"] = {"query": q_jp, **({"brand": brx} if brx else {})}
    if info and info.get("known"):
        queries["vsp"] = {"query": q_en, "brand": brx}
        queries["trefac"] = {"query": q_jp, "brand": brx}
        for k, s in SHOPIFY_SHOPS.items():
            queries[k] = {"query": q_jp if s["lang"] == "jp" else q_en, "brand": brx}
    # the shops are too broad to ask without a known brand, unless the visitor picked that one store (_live_candidates)
    by_store = {k: {"query": q, **({"brand": brx} if brx else {})} for k, q in
                [("vsp", q_en), ("trefac", q_jp), *((k, q_jp if s["lang"] == "jp" else q_en) for k, s in SHOPIFY_SHOPS.items())] if q}
    if q_en and info and ebay_enabled():          # eBay keyword search is too broad without a brand
        queries["ebay"] = {"query": q_en, "brand": brx}
        queries["ebay_intl"] = {"query": q_en, "brand": brx}
    # photo-only with a plausible (not certain) brand: one extra Yahoo JP query for it
    suspect = None
    if brand_src is None and tags.get("brand") and (tags.get("brand_p") or 0) >= 0.4 and cdef:
        suspect = tags["brand"]
        queries["yahoojp_brand"] = {"query": f"{taxonomy.BRANDS[suspect][3]} {cdef[2]}"}
    detected = tagger.describe({**tags, "brand": None}) if tags else ""
    return {"brand": (info or {}).get("brand"), "brand_info": info, "brand_source": brand_src, "suspect_brand": suspect,
            "category": cat, "category_source": cat_src, "color": color, "keywords": keywords,
            "q_en": q_en, "q_jp": q_jp, "queries": queries, "by_store": by_store, "detected": detected,
            "niche": cdef[5] if cdef else "other"}


_SRC_FN = {"grailed": "grailed", "poshmark": "poshmark", "yahoojp": "yahoojp", "yahoojp_brand": "yahoojp",
           "secondstreet": "secondstreet", "rakuma": "rakuma", "bunjang": "bunjang", "vsp": "vsp", "ebay": "ebay", "ebay_intl": "ebay_intl",
           "trefac": "trefac", **{k: k for k in SHOPIFY_SHOPS}}


def _run_source(name, params):
    fn = SOURCES[_SRC_FN[name]]
    # live auctions get a momentum-only final-price estimate (no extra closed-search request inside a live search)
    return auctions.apply(fn(params, params.get("query") or "", timeout=SOURCE_BUDGET - 1))


def live_noise(l):
    """Reason to drop a live listing outright ('' = keep)."""
    t = l.get("title") or ""
    if (l.get("price") or 0) <= 0:
        return "no price"
    if filters.WANTED.search(t):
        return "wanted post"
    if filters.ACCESSORY.search(t):
        return "accessory / packaging"
    if filters.BROKEN.search(t):
        return "incomplete"
    if filters.KIDS.search(t):
        return "kids"
    return ""


def _kw_overlap(title, words):
    t = (title or "").lower()
    return sum(1 for w in words if w and w in t)


def select_lane(items, plan, quota, seen):
    """One source's candidates: noise-filtered, de-duped across sources, keyword hits first."""
    words = [w for w in re.split(r"\s+", taxonomy.norm(plan.get("keywords") or "")) if len(w) > 2]
    if plan.get("category"):
        words += [taxonomy.CATEGORIES[plan["category"]][2]]
    lane = []
    if (plan.get("facets") or {}).get("q") and any(translate.needs_translation(l.get("title")) for l in items):
        translate.annotate(items, timeout=4)   # a keyword filter must see the English title of JP/KR listings (one batch)
    for l in items:
        if l["id"] in seen or not l.get("image") or live_noise(l):
            continue
        if plan.get("facets") and not facets.row_ok(l, plan["facets"]):   # gender / size filter chosen on the form
            continue
        seen.add(l["id"])
        lane.append(l)
    lane.sort(key=lambda l: -_kw_overlap(l["title"], words))   # stable: newest first within ties
    if plan.get("text"):      # typed search: this source's good matches, cheapest first
        lane = sorting.cheapest_match([{**l, "tier": -1 if fake_worded(l) else facets.match_tier(l, plan["text"])} for l in lane])
    return lane[:quota]


def _feat(url):
    # two polite lanes per image CDN (thumbnails only; listing pages stay one-at-a-time per host)
    if vision.memory_tight():   # never push a nearly-full instance over the edge for one more thumbnail
        f = images.cached(url)
        return f if f and f.get("emb") is not None else None
    return images.features_for(url, gap=LIVE_IMG_GAP, timeout=8, lane=1 + (sum(map(ord, url)) % 2))


def fake_worded(l):
    """Replica wording, or the seller calls it '-style' / '-like' (ジオバスケット風): hidden unless fakes are asked for."""
    return filters.is_fake(f"{l.get('title') or ''} {l.get('extra') or ''}") or bool(filters.LOOKALIKE.search(l.get("title") or ""))


def _as_candidate(l, x):
    fake = fake_worded(l)
    return {**l, "emb": x["emb"], "phash": x["phash"], "dhash": x["dhash"], "color": x["color"],
            "verdict": "Replica wording" if fake else "Live · not yet assessed", "auth_score": None,
            "reasons": [{"signal": "Wording", "label": "replica wording", "impact": -30,
                         "detail": "Replica or '-style' lookalike wording in the title"}] if fake else [],
            "live": True, "fake_words": fake, "cat": tagger.category_of(x.get("emb"))}


def live_busy():
    """True while a live search is running (the inline poller waits instead of starting a scan)."""
    if LIVE_LOCK.acquire(blocking=False):
        LIVE_LOCK.release()
        return False
    return True


def live_candidates(qf, plan, budget=TOTAL_BUDGET, run=_run_source, feat=_feat, limit=LIVE_MAX):
    if not LIVE_LOCK.acquire(timeout=budget):
        raise SearchError("Another live search is running on this small free server; try again in a few seconds.")
    memory.search_started()   # background scan pauses its photo analysis until we're done + cooldown
    try:
        if vision.memory_tight() and (memory.trim() or 0) >= vision.SOFT_LIMIT_MB:
            raise SearchError("The free server is busy scanning right now; try again in a minute or use 'Indexed only'.")
        found, info = _live_candidates(qf, plan, budget, run, feat, limit)
        return availability.drop_gone(found), info
    finally:
        LIVE_LOCK.release()
        memory.search_finished()
        memory.trim()


def _live_candidates(qf, plan, budget, run, feat, limit):
    """Pipelined live search: every source is fetched in parallel and, as soon as one returns,
    its best `quota` listings start downloading thumbnails (per-CDN polite gap) while the
    other sources are still loading. Hard deadline; stragglers are dropped, never retried.
    Returns (candidates with features, info)."""
    t0 = time.time()
    deadline = t0 + budget
    store = (plan.get("facets") or {}).get("platform")
    queries = queries_for(plan.get("queries") or {}, store) or (queries_for(plan.get("by_store") or {}, store) if store else {})
    # the thumbnail budget (= RAM/latency) stays `limit` however many sources run
    # (the first sources get the remainder, so no slot is wasted)
    share, extra = divmod(limit, max(1, len(queries)))
    quota = {n: max(1, min(limit if store else LIVE_PER_SOURCE, share + (i < extra))) for i, n in enumerate(queries)}
    src = {_pool.submit(run, n, p): n for n, p in queries.items()}
    imgs, status, seen, fetched = {}, {}, set(), 0
    try:
        for f in as_completed(src, timeout=SOURCE_BUDGET):
            n = src[f]
            try:
                items = f.result()
                status[n] = f"ok ({len(items)})"
                fetched += len(items)
            except Blocked as e:
                status[n], items = f"blocked: {e}", []
            except Exception as e:
                status[n], items = f"error: {type(e).__name__}", []
            for l in select_lane(items, plan, quota[n], seen):
                imgs[_pool.submit(feat, l["image"])] = l
    except FuturesTimeout:
        pass
    for f, n in src.items():
        status.setdefault(n, "timed out")
    t1 = time.time()
    done, pending = wait(imgs, timeout=max(0.5, deadline - time.time()))
    for f in pending:
        f.cancel()
    out = [_as_candidate(imgs[f], f.result()) for f in imgs if f in done and not f.exception() and f.result()]
    rss = None
    try:
        rss = next(int(l.split()[1]) // 1024 for l in open("/proc/self/status") if l.startswith("VmRSS:"))
    except (OSError, StopIteration):
        pass
    return out, {"rss_mb": rss, "status": status, "fetched": fetched, "considered": len(imgs), "embedded": len(out),
                 "skipped": len(pending), "t_pages": round(t1 - t0, 1), "t_total": round(time.time() - t0, 1)}


def rank_live(qf, cands, plan, k=24, show_fakes=False):
    """Visual similarity + category agreement (same garment +0.08, same Grailed department +0.03)."""
    qcat = plan.get("category")
    qdept = taxonomy.CATEGORIES[qcat][3] if qcat in taxonomy.CATEGORIES else None
    res = []
    for c in cands:
        if c.get("fake_words") and not show_fakes:
            continue
        s, parts = vision.similarity(qf, c)
        bonus = 0.0
        if qcat and "cat" not in c:
            c = {**c, "cat": tagger.category_of(c.get("emb"))}
        if qcat and c.get("cat"):
            if c["cat"] == qcat:
                bonus = 0.08
            elif taxonomy.CATEGORIES.get(c["cat"], [None] * 4)[3] == qdept:
                bonus = 0.03
        if bonus:
            parts["category"] = bonus
        res.append({**{k_: v for k_, v in c.items() if k_ != "emb"}, "sim": round(min(1.0, s + bonus), 4), "parts": parts})
    res.sort(key=lambda r: -r["sim"])
    return res[:k]


# ------------------------------------------------------------------ typed search (no photo)
TEXT_LIVE_MAX = 182      # listings kept from a typed live search (no thumbnails are fetched, so more than LIVE_MAX)
TEXT_K = 48              # results shown
_NO_PHOTO = {"emb": None, "phash": None, "dhash": None, "color": None}


def fix_text(hint):
    """(text to search, corrected text or None): misspelt brands and garments fixed before asking the marketplaces."""
    hint = re.sub(r"\s+", " ", str(hint or "")).strip()[:80]
    if not query.plain(hint).strip():
        raise SearchError("Type what you're looking for, e.g. 'Rick Owens geobasket', or add a photo.")
    fixed = query.correct(hint)
    return fixed or hint, fixed


def text_live(plan):
    """Listings from every marketplace for a typed search. Same locks, time budget and noise filter as photo search."""
    return live_candidates(None, plan, feat=lambda url: _NO_PHOTO, limit=TEXT_LIVE_MAX)


def text_indexed(text, days=30, include_quarantined=False, limit=TEXT_K):
    """Stored listings (all watches) that match every word."""
    skip = [authenticity.NOISE] + ([] if include_quarantined else [authenticity.QUARANTINE])
    with db.conn() as c:
        rows = c.execute("SELECT watch_id, id, title, title_en, seller, platform, price FROM listings WHERE last_seen >= ? "
                         f"AND {availability.live_sql()} AND COALESCE(verdict,'') NOT IN ({','.join('?' * len(skip))}) ORDER BY COALESCE(score,-1) DESC LIMIT ?",
                         (time.time() - days * 86400, *skip, scan.TEXT_ROWS)).fetchall()
        only = scan.match_ids(rows, {"q": text, "q_used": text}, limit)
        if not only:
            return []
        ids = sorted({i for _, i in only})
        rows = c.execute("SELECT watch_id, id, platform, title, price, condition, size, url, image, seller, verdict, auth_score, "
                         f"reasons, score, gender, title_en, auction, location FROM listings WHERE id IN ({','.join('?' * len(ids))}) "
                         "ORDER BY COALESCE(score,-1) DESC", ids).fetchall()
    return scan.load_rows([r for r in rows if (r["watch_id"], r["id"]) in only])


def rank_text(rows, text, k=TEXT_K, fill=10):
    """Listings that match every word, lowest delivered price first within each match tier. Only when fewer than `fill` do, add the ones that match at least half."""
    full, part, seen = [], [], set()
    for r in rows:
        s, share, tier = query.score(text, " ".join(str(r.get(x) or "") for x in ("title", "title_en", "brand")),
                                         f"{r.get('seller') or ''} {r.get('platform') or ''}")
        tier = facets.borrowed_tier(r, text, tier)
        key = r.get("url") or r["id"]
        if tier < 0 or key in seen or share < 0.5:
            continue
        seen.add(key)
        (full if share == 1 else part).append({**{k_: v for k_, v in r.items() if k_ != "emb"}, "sim": s, "parts": {"words": s},
                                               "tier": tier, "best": tier * 1e6 - (sorting.door_price(r) or 0)})
    full = sorting.cheapest_match(full)
    part.sort(key=lambda r: (-r["sim"], sorting.door_price(r) or 0))
    return (full + sorting.cheapest_match(part[:max(0, fill - len(full))]))[:k]


def text_search(text, f=None, live=True, show_fakes=False, k=TEXT_K, country=None):
    """-> {plan, results, live, info}: a typed search over the marketplaces and / or the stored listings."""
    plan = {**plan_live({}, text), "text": text}
    plan["facets"] = f if f and facets.active(f) else None
    rows = [r for r in text_indexed(text, include_quarantined=show_fakes) if not plan["facets"] or facets.row_ok(r, plan["facets"])]
    found, info = None, None
    if live and plan["queries"]:
        found, info = text_live(plan)
        found = [c for c in found if show_fakes or not c["fake_words"]]
        for c in found:
            if plan["brand"] and c["platform"] in ("Grailed", "Poshmark"):   # came from the brand's own page
                c["brand"] = plan["brand"]
    rows += found or []
    shipping.annotate(rows, country)
    return {"plan": plan, "results": rank_text(rows, text, k), "info": info, "live": found}


def brand_terms(brand):
    """Lower-case title words that identify a brand (name, aliases, Japanese name)."""
    if not brand:
        return []
    al, _, _, jp, _ = taxonomy.BRANDS.get(brand, ([], "", "", "", ""))
    return [t for t in {taxonomy.norm(brand), *(taxonomy.norm(a) for a in al), jp.lower()} if t and len(t) > 1]


def merge_results(indexed, live, k=30, strong=0.55, need_category=False, brand=None):
    """Live matches first-class; indexed matches kept when strong (and, when the query's garment
    is known, only if they are the same kind of garment; when the user named a brand, only that
    brand). De-duped by listing id/url."""
    seen, out = set(), []
    terms = brand_terms(brand)
    keep = [r for r in indexed if r["sim"] >= strong and (not need_category or "category" in r.get("parts", {}))
            and (not terms or any(t in taxonomy.norm(f"{r.get('title') or ''} {r.get('title_en') or ''}") for t in terms))]
    for r in sorted(live + keep, key=lambda r: -r["sim"]):
        keys = {r.get("url") or r.get("id"), ("t", (r.get("title") or "").strip().lower(), r.get("phash"))}
        if keys & seen:   # same listing, or the same photo + title relisted by one seller
            continue
        seen |= keys
        out.append(r)
    return out[:k]


# ------------------------------------------------------------------ "Watch this item"
def save_search_ref(qf, image_url=None):
    """Keep the query photo's features for a day so 'Watch this item' can attach it as a reference."""
    tok = secrets.token_urlsafe(12)
    now = time.time()
    with db.conn() as c:
        c.execute("DELETE FROM search_refs WHERE created_at < ?", (now - 86400,))
        c.execute("INSERT INTO search_refs(token, image_url, phash, dhash, color, emb, thumb, created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (tok, image_url or "", qf["phash"], qf["dhash"], json.dumps(qf["color"]), vision.to_bytes(qf.get("emb")),
                   qf["thumb"], now))
    return tok


def attach_search_ref(wid, token):
    """Copy a saved search photo into the watch's reference photos. Returns True if attached."""
    if not token:
        return False
    with db.conn() as c:
        r = c.execute("SELECT * FROM search_refs WHERE token=?", (token[:40],)).fetchone()
        if not r:
            return False
        c.execute("INSERT INTO refs(watch_id, source, image_url, phash, color, emb, thumb, created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (wid, "visual search", r["image_url"] or "", r["phash"], r["color"], r["emb"], r["thumb"], time.time()))
    return True


def watch_prefill(plan, product=None, token=None, retail=None):
    """Fields for /watches/new from a search (brand, query, sources, reference photo token)."""
    info = plan.get("brand_info")
    cdef = taxonomy.CATEGORIES.get(plan.get("category") or "")
    name = (product or {}).get("name") or " ".join(x for x in (plan.get("brand"), plan.get("keywords")) if x) or "Visual search item"
    must = ""
    if cdef:
        must = "|".join(dict.fromkeys(x for x in (cdef[1].split()[-1], cdef[2].split()[-1]) if x))
    pre = {"name": name[:80], "niche": plan.get("niche") or "other", "query": (plan.get("keywords") or "")[:80],
           "must_include": must, "yahoojp_query": plan.get("q_jp") or "", "ref_token": token or "",
           "product_url": (product or {}).get("url") or "", "grailed_paths": "", "poshmark_brand": ""}
    if info:
        pre["grailed_paths"] = info["grailed"] + (f"/{cdef[3]}" if cdef else "")
        pre["poshmark_brand"] = info["poshmark"]
    r = retail or (product or {}).get("price_usd")
    if r:
        pre["retail"] = round(float(r))
    return pre


def rank(qf, candidates, k=24):
    res = []
    for c in candidates:
        s, parts = vision.similarity(qf, c)
        res.append({**{k_: v for k_, v in c.items() if k_ not in ("emb",)}, "sim": s, "parts": parts})
    res.sort(key=lambda r: -r["sim"])
    return res[:k]


# ------------------------------------------------------------------ watch references
def add_ref(wid, source, data=None, url=None):
    if data is None:
        data = fetch_user_image(url)
    try:
        f = vision.features(data)
    except vision.ImageError as e:
        raise SearchError(str(e))
    except Exception:
        raise SearchError("Couldn't read that image.")
    with db.conn() as c:
        n = c.execute("SELECT COUNT(*) AS n FROM refs WHERE watch_id=?", (wid,)).fetchone()["n"]
        if n >= 8:
            raise SearchError("A watch can have at most 8 reference photos.")
        c.execute("INSERT INTO refs(watch_id, source, image_url, phash, color, emb, thumb, created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (wid, source, url or "", f["phash"], json.dumps(f["color"]), vision.to_bytes(f["emb"]), f["thumb"],
                   time.time()))
    return f


def import_product(wid, product_url, max_images=4):
    """Pull name/retail/official images from an official product page (JSON-LD, Shopify, OG)."""
    try:
        data = pi.import_url(product_url)
    except pi.ImportError_ as e:
        raise SearchError(str(e))
    added, errors = 0, []
    for img in (data.get("images") or [])[:max_images]:
        try:
            add_ref(wid, "product page", url=img)
            added += 1
        except SearchError as e:
            errors.append(str(e))
    return {"name": data.get("name"), "brand": data.get("brand"), "retail": data.get("price_usd"),
            "added": added, "errors": errors[:2]}
