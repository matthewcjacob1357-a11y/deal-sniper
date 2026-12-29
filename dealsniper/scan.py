"""Run one watch: fetch every source, text-filter, analyse photos, run the
Authenticity Engine, update the (clean-only) comp pool, score, and alert."""
import logging, json, os, re, time

from . import alerts, auctions, authenticity, availability, db, email_alerts, facets, filters, images, memory, scoring, sorting, sources, translate, vision
from .fetch import Blocked
from .sources import SOURCES

log = logging.getLogger("dealsniper.scan")
MAX_NEW_IMAGES = int(os.environ.get("DS_MAX_NEW_IMAGES", "40"))   # per scan; the rest next scan


def norm_title(t):
    return re.sub(r"[\W_]+", " ", (t or "").lower()).strip()   # unicode-aware: two different JP/KR titles are not "the same title"


def dedupe(listings):
    """Same id twice, or the same item cross-posted (same title + price) -> keep one."""
    seen_ids, seen_keys, out = set(), set(), []
    for l in listings:
        key = (norm_title(l["title"]), round(l["price"]))
        if l["id"] in seen_ids or key in seen_keys:
            continue
        seen_ids.add(l["id"])
        seen_keys.add(key)
        out.append(l)
    return out


def fetch_all(watch):
    got, status = [], {}
    for name, params in (watch.get("sources") or {}).items():
        fn = SOURCES.get(name)
        if not fn:
            status[name] = "unknown source"
            continue
        try:
            items = fn(params or {}, watch.get("query") or "")
            got += items
            status[name] = f"ok ({len(items)})"
        except Blocked as e:
            status[name] = f"blocked: {e}"
        except Exception as e:
            status[name] = f"error: {type(e).__name__}"
    try:
        mailed = email_alerts.for_watch(watch)      # last, so a listing also read from the marketplace itself wins
    except Exception as e:
        mailed, status["email alerts"] = [], f"error: {type(e).__name__}"
    if mailed:
        got += mailed
        status["email alerts"] = f"ok ({len(mailed)})"
    return dedupe(got), status


def load_refs(wid):
    with db.conn() as c:
        rows = c.execute("SELECT * FROM refs WHERE watch_id=?", (wid,)).fetchall()
    for r in rows:
        r["emb"] = vision.from_bytes(r["emb"])
        r["color"] = json.loads(r["color"] or "null")
    return rows


def photo_history(exclude_ids, days=60):
    since = time.time() - days * 86400
    with db.conn() as c:
        rows = c.execute("SELECT * FROM photo_index WHERE seen_at>=?", (since,)).fetchall()
    return [r for r in rows if r["listing_id"] not in exclude_ids]


def translate_listings(listings, timeout=20):
    """Set l['title_en'] once per scan: English titles map to themselves, JP/KR ones get one batched translation
    (memory + DB cache first, so a re-scan costs nothing). '' = not translated yet (the boot backfill retries).
    Raw JP/KR condition labels are mapped by dictionary to the app's English labels."""
    foreign = [l["title"] for l in listings if translate.needs_translation(l.get("title"))]
    tr = translate.translate_batch(foreign, timeout=timeout) if foreign else translate.Translations()
    for l in listings:
        t = l.get("title") or ""
        l["title_en"] = tr.get(t, "") if t in tr and t not in tr.fallback else ("" if translate.needs_translation(t) else t)
        if l.get("condition") and translate.needs_translation(l["condition"]):
            l["condition"] = translate.translate_condition(l["condition"], "Not specified")
    return tr


STAGE = {"s": "idle"}


def _mem(watch, stage):
    STAGE["s"] = f"scan {watch.get('id')} {stage}"
    log.warning("scan %s %s: rss=%sMB", watch.get("id"), stage, vision.rss_mb())


def attach_features(listings, budget=MAX_NEW_IMAGES, get=images.features_for, pause=memory.wait_until_settled):
    """Hashes/colour for every photo; CLIP only for text-clean listings. Cached per URL.
    Pauses while a visitor image search runs (and its cooldown), and stops fetching new photos
    if the process nears the free instance's memory limit (checked before every new photo)."""
    new = 0
    for l in sorted(listings, key=lambda x: bool(x.get("text_reason"))):  # clean ones first
        if not l.get("image"):
            l["feat"] = None
            continue
        f = images.cached(l["image"])
        want_clip = not l.get("text_reason")
        if f is None or (want_clip and f.get("emb") is None and vision.clip_available()):
            if new < budget:
                pause()   # never analyse photos at the same time as a live search
                if vision.memory_tight() and (memory.trim() or 0) >= vision.SOFT_LIMIT_MB:
                    log.warning("scan: memory tight (rss=%sMB), deferring remaining photos", vision.rss_mb())
                    budget = new
            if new >= budget:
                l["feat"] = f
                continue
            new += 1
            f = get(l["image"], want_clip=want_clip)
            if new % 10 == 0:
                memory.trim()
        l["feat"] = f
    if new:
        memory.trim()
    return new


def estimate_auctions(watch, listings, status, now, closed=None):
    """Live Yahoo JP auctions: price = estimated final (dealsniper/auctions.py). Closed-auction comps come from
    `closed` (tests) or one cached Yahoo closed-search request for the watch's Yahoo JP query."""
    live = [l for l in listings if auctions.info(l)]
    if not live:
        return
    if closed is None:
        q = ((watch.get("sources") or {}).get("yahoojp") or {}).get("query") or watch.get("query") or ""
        try:
            closed = sources.yahoojp_closed(q) if q else []
        except Exception as e:   # Blocked / network: momentum-only estimates, the scan carries on
            closed = []
            status["yahoojp closed"] = f"skipped: {type(e).__name__}"
    comps, kind = auctions.comp_prices(closed, watch, now)
    auctions.apply(live, comps, kind, now)
    status["auctions"] = f"{len(live)} live, {len(comps)} closed comps" + (f" ({kind})" if kind else "")


def run_watch(watch, send_alerts=True, listings=None, now=None, analyse_images=True, closed=None):
    now = now or time.time()
    fetched_live = listings is None
    if fetched_live:
        _mem(watch, "start")
        listings, status = fetch_all(watch)
        _mem(watch, f"fetched {len(listings)}")
    else:
        listings, status = dedupe(listings), {"fixture": f"ok ({len(listings)})"}
        closed = [] if closed is None else closed   # fixtures never touch the network
    try:
        translate_listings(listings)
    except Exception as e:   # translation is a nicety; a scan never fails because of it
        log.warning("scan %s: translation skipped (%s)", watch.get("id"), e)
        for l in listings:
            l.setdefault("title_en", "" if translate.needs_translation(l.get("title")) else l.get("title") or "")
    for l in listings:
        l["condition"] = filters.parse_condition(l["title"], l.get("condition"))
        ok, reason = filters.classify(l, watch)
        l["text_reason"] = "" if ok else reason
        l.setdefault("feat", None)
    estimate_auctions(watch, listings, status, now, closed)
    n_img = attach_features(listings) if analyse_images else 0
    status["photos"] = f"{sum(1 for l in listings if l.get('feat'))} analysed ({n_img} new)"
    if listings and analyse_images:
        _mem(watch, f"photos {n_img} new")
    refs = load_refs(watch["id"])
    with db.conn() as c:
        first_scan = c.execute("SELECT COUNT(*) AS n FROM listings WHERE watch_id=?", (watch["id"],)).fetchone()["n"] == 0
        prev = {r["id"]: r for r in c.execute(
            "SELECT id, price, alerted FROM listings WHERE watch_id=?", (watch["id"],))}
        hist_rows = db.comp_rows(c, watch["id"])
    ids = {l["id"] for l in listings}
    hist_comps = [r["price"] for r in hist_rows if r["id"] not in ids]
    pre_base = scoring.baseline(scoring.comp_pool(hist_rows, watch), watch.get("ask_to_sale"))
    hist = photo_history(ids)
    _mem(watch, f"history {len(hist)} refs {len(refs)}")
    verdicts = authenticity.assess(listings, watch, history=hist, refs=refs,
                                   comp_prices=hist_comps, market=pre_base.get("ask_median"))
    _mem(watch, "assessed")
    rejected, counts = {}, {}
    with db.conn() as c:
        for l in listings:
            v = verdicts[l["id"]]
            ok = v["verdict"] in authenticity.COMP_OK
            is_comp = l.get("comp") is not False and authenticity.comp_eligible(v)
            counts[v["verdict"]] = counts.get(v["verdict"], 0) + 1
            reason = v["noise"] or ("" if ok else "; ".join(r["label"] for r in v["reasons"] if r["impact"] < 0)[:300])
            if not ok:
                key = v["noise"] or "likely fake"
                rejected[key] = rejected.get(key, 0) + 1
            if l.get("feat"):
                c.execute("""INSERT INTO photo_index(phash, platform, seller, listing_id, image_url, seen_at)
                             VALUES(?,?,?,?,?,?) ON CONFLICT(listing_id, image_url) DO UPDATE SET seen_at=excluded.seen_at""",
                          (l["feat"]["phash"], l["platform"], l.get("seller") or "", l["id"], l["image"], now))
            p = prev.get(l["id"])
            c.execute("""INSERT INTO listings(watch_id,id,platform,title,price,shipping,condition,size,comp,url,image,
                       seller,location,listed_at,first_seen,last_seen,ok,reason,last_price,auth_score,verdict,reasons,ref_sim,gender,title_en,auction,ends_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(watch_id,id) DO UPDATE SET price=excluded.price, shipping=excluded.shipping,
                       title=excluded.title, condition=excluded.condition, image=excluded.image,
                       last_seen=excluded.last_seen, ok=excluded.ok, reason=excluded.reason,
                       last_price=excluded.last_price, auth_score=excluded.auth_score, verdict=excluded.verdict,
                       reasons=excluded.reasons, ref_sim=excluded.ref_sim, comp=excluded.comp, gender=excluded.gender, size=excluded.size,
                       auction=excluded.auction, ends_at=excluded.ends_at,
                       title_en=CASE WHEN excluded.title_en<>'' THEN excluded.title_en
                       WHEN listings.title=excluded.title THEN listings.title_en ELSE '' END""",
                      (watch["id"], l["id"], l["platform"], l["title"], l["price"], l.get("shipping"),
                       l["condition"], l.get("size") or "", int(is_comp), l["url"],
                       l.get("image"), l.get("seller"), l.get("location"), l.get("listed_at"), now, now, int(ok),
                       reason, p["price"] if p else l["price"], v["score"], v["verdict"], json.dumps(v["reasons"]),
                       v["ref_sim"], facets.infer_gender(l), l.get("title_en") or "",
                       json.dumps(l["auction"]) if auctions.info(l) else None,
                       l["auction"]["ends_at"] if auctions.info(l) else None))
            l["_ok"], l["_comp"] = ok, is_comp
        pool = scoring.comp_pool(db.comp_rows(c, watch["id"]), watch)
        base = scoring.baseline(pool, watch.get("ask_to_sale"))
        new_deals, scored = [], 0
        for l in listings:
            if not l["_ok"]:
                c.execute("UPDATE listings SET score=0, math=? WHERE watch_id=? AND id=?", ("{}", watch["id"], l["id"]))
                continue
            loo = list(pool)
            if l.get("_comp") and l["price"] in loo:
                loo.remove(l["price"])  # leave-one-out: a listing never sets its own comp
            b = scoring.baseline(loo, watch.get("ask_to_sale"))
            m = scoring.score(l, b, watch, watch.get("market_override"))
            v = verdicts[l["id"]]
            if m.get("market"):
                m["comps"] = b["n"]
                m["auth"] = v["score"]
                m["confidence"] = round(m["confidence"] * (0.5 + v["score"] / 200), 3)
                m["score"] = round(m["score"] * (0.5 + v["score"] / 200), 1)
                sm = filters.size_match(l, watch.get("sizes"))
                m["size_ok"] = sm
                if sm is None and watch.get("sizes"):
                    m["confidence"] = round(m["confidence"] * 0.9, 3)
                    m["score"] = round(m["score"] * 0.9, 1)
            else:
                sm = None
            scored += 1
            c.execute("UPDATE listings SET score=?, math=? WHERE watch_id=? AND id=?",
                      (m.get("score", 0), json.dumps(m), watch["id"], l["id"]))
            p = prev.get(l["id"])
            is_new = p is None
            # an auction's estimate drifts as time passes; that is not a seller cutting the price
            dropped = p is not None and p["price"] and l["price"] <= p["price"] * 0.95 and not auctions.info(l)
            under_cap = not watch.get("max_price") or l["price"] <= float(watch["max_price"])
            if m.get("market") and scoring.is_alert(m, watch) and under_cap and sm is not False \
                    and (is_new or dropped) and not first_scan and not (p and p["alerted"] and not dropped):
                new_deals.append((l, m, "price drop" if dropped else "new listing", v))
        if first_scan:
            status["note"] = "first scan builds the comp pool; alerts start next scan"
        status["verdicts"] = counts
        c.execute("UPDATE watches SET last_scan=?, last_status=? WHERE id=?", (now, json.dumps(status), watch["id"]))
    _mem(watch, "saved")
    STAGE["s"] = "idle"
    if send_alerts and fetched_live:    # never alert about something that has just sold
        new_deals = [d for d in new_deals if availability.check(d[0]["url"], fresh=True) not in availability.LABELS]
    sent = []
    for l, m, why, v in new_deals:
        if send_alerts:
            sent += alerts.send(watch, l, m, v)
        with db.conn() as c:
            c.execute("UPDATE listings SET alerted=1 WHERE watch_id=? AND id=?", (watch["id"], l["id"]))
    return {"watch": watch["name"], "fetched": len(listings), "scored": scored, "rejected": rejected,
            "verdicts": counts, "baseline": base, "status": status,
            "new_deals": [(l["title"], l["price"], m, why) for l, m, why, v in new_deals], "alerts_sent": sent}


TEXT_ROWS = 20000     # most listings one text search looks through (titles only, highest score first)


def search_deals(f, wid=None, limit=400, min_score=0):
    """top_deals for a text search: looks through every scored deal, not just the best `limit`, reading only the text
    columns, then loads the full rows of the matches. Fixes misspellings in f (facets.fix_q)."""
    sql = ("SELECT l.watch_id, l.id, l.title, l.title_en, l.seller, l.platform, l.price FROM listings l JOIN watches w ON w.id=l.watch_id "
           "WHERE l.ok=1 AND l.score>?" + (" AND l.watch_id=?" if wid else "") +
           f" AND {availability.live_sql('l.')} AND l.last_seen >= w.last_scan - 3600 ORDER BY COALESCE(l.score,-1) DESC LIMIT ?")
    with db.conn() as c:
        rows = c.execute(sql, [min_score, *([wid] if wid else []), TEXT_ROWS]).fetchall()
    return top_deals(wid, limit, min_score, only=match_ids(rows, f, limit))


def match_ids(rows, f, limit):
    """{(watch_id, id)} of the `limit` best rows (good matches, then lowest price) for the search text in f."""
    rows = [r for r in rows if facets.platform_ok(r.get("platform"), f.get("platform"))]
    texts = [facets.haystack(r) for r in rows]
    facets.fix_q(f, texts)
    hits = [r for r, t in zip(rows, texts) if facets.q_ok(t, f["q_used"])]
    if len(hits) > limit:
        hits = sorting.cheapest_match([{**r, "tier": facets.match_tier(r, f["q_used"])} for r in hits])
    return {(r["watch_id"], r["id"]) for r in hits[:limit]}


def top_deals(wid=None, limit=50, min_score=0, only=None, platform=None):
    """Best scored current deals. only = {(watch_id, id)} restricts it to those listings."""
    if only is not None and not only:
        return []
    q = ("SELECT l.*, w.name AS watch, w.niche AS niche FROM listings l JOIN watches w ON w.id=l.watch_id "
         "WHERE l.ok=1 AND l.score>?")
    args = [min_score]
    if wid:
        q += " AND l.watch_id=?"
        args.append(wid)
    if platform:      # in SQL, so a store whose deals score low is not cut off by the limit
        q += " AND LOWER(l.platform)=?"
        args.append(platform.lower())
    if only is not None:
        ids = sorted({i for _, i in only})
        q += f" AND l.id IN ({','.join('?' * len(ids))})"
        args += ids
        limit = TEXT_ROWS     # the same listing can sit in several watches; the pairs are checked below
    q += f" AND {availability.live_sql('l.')} AND l.last_seen >= w.last_scan - 3600 ORDER BY COALESCE(l.score,-1) DESC LIMIT ?"
    args.append(limit)
    with db.conn() as c:
        rows = c.execute(q, args).fetchall()
    if only is not None:
        rows = [r for r in rows if (r["watch_id"], r["id"]) in only]
    return load_rows(rows)


def load_rows(rows, now=None):
    """Decode the JSON columns of listing rows (math, reasons, auction) and add auction time-left fields."""
    for r in rows:
        r["math"] = json.loads(r.get("math") or "{}")
        r["reasons"] = json.loads(r.get("reasons") or "[]")
        r["gone"] = availability.state(r, now)
        a = r.get("auction")
        r["auction"] = json.loads(a) if isinstance(a, str) and a else (a if isinstance(a, dict) else None)
    return auctions.annotate(rows, now)
