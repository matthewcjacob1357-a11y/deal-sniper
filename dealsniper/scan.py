"""Run one watch: fetch every source, filter noise, update the comp pool,
score, and alert on new (or newly price-dropped) deals."""
import json, re, time

from . import alerts, db, filters, scoring
from .fetch import Blocked
from .sources import SOURCES


def norm_title(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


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
            status[name] = f"error: {type(e).__name__}: {str(e)[:80]}"
    return dedupe(got), status


def run_watch(watch, send_alerts=True, listings=None, now=None):
    now = now or time.time()
    if listings is None:
        listings, status = fetch_all(watch)
    else:
        listings, status = dedupe(listings), {"fixture": f"ok ({len(listings)})"}
    with db.conn() as c:
        first_scan = c.execute("SELECT COUNT(*) n FROM listings WHERE watch_id=?", (watch["id"],)).fetchone()["n"] == 0
        prev = {r["id"]: dict(r) for r in c.execute(
            "SELECT id, price, alerted, first_seen FROM listings WHERE watch_id=?", (watch["id"],))}
        rejected = {}
        for l in listings:
            l["condition"] = filters.parse_condition(l["title"], l.get("condition"))
        suspects = filters.suspect_flags([l for l in listings if filters.classify(l, watch)[0]],
                                         retail=watch.get("retail"))
        for l in listings:
            ok, reason = filters.classify(l, watch)
            if ok and l["id"] in suspects:
                ok, reason = False, "suspected counterfeit: " + suspects[l["id"]]
            if not ok:
                rejected[reason] = rejected.get(reason, 0) + 1
            p = prev.get(l["id"])
            c.execute("""INSERT INTO listings(watch_id,id,platform,title,price,shipping,condition,size,comp,url,image,
                       seller,location,listed_at,first_seen,last_seen,ok,reason,last_price)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(watch_id,id) DO UPDATE SET price=excluded.price, shipping=excluded.shipping,
                       title=excluded.title, last_seen=excluded.last_seen, ok=excluded.ok,
                       reason=excluded.reason, last_price=?""",
                      (watch["id"], l["id"], l["platform"], l["title"], l["price"], l.get("shipping"),
                       l["condition"], l.get("size") or "", 0 if l.get("comp") is False else 1, l["url"], l.get("image"), l.get("seller"), l.get("location"),
                       l.get("listed_at"), now, now, int(ok), reason, l["price"],
                       p["price"] if p else l["price"]))
            l["_ok"] = ok
        pool = scoring.comp_pool(db.comp_rows(c, watch["id"]), watch)
        base = scoring.baseline(pool, watch.get("ask_to_sale"))
        new_deals, scored = [], 0
        for l in listings:
            if not l["_ok"]:
                continue
            loo = list(pool)
            if l.get("comp") is not False and l["price"] in loo:
                loo.remove(l["price"])  # leave-one-out: a listing never sets its own comp
            b = scoring.baseline(loo, watch.get("ask_to_sale"))
            m = scoring.score(l, b, watch, watch.get("market_override"))
            m["comps"] = b["n"]
            sm = filters.size_match(l, watch.get("sizes"))
            m["size_ok"] = sm
            if sm is None and watch.get("sizes"):
                m["confidence"] = round(m["confidence"] * 0.9, 3)
                m["score"] = round(m["score"] * 0.9, 1)
            scored += 1
            c.execute("UPDATE listings SET score=?, math=? WHERE watch_id=? AND id=?",
                      (m.get("score", 0), json.dumps(m), watch["id"], l["id"]))
            p = prev.get(l["id"])
            is_new = p is None
            dropped = p is not None and p["price"] and l["price"] <= p["price"] * 0.95
            under_cap = not watch.get("max_price") or l["price"] <= float(watch["max_price"])
            if scoring.is_alert(m, watch) and under_cap and sm is not False and (is_new or dropped) and not first_scan:
                if not (p and p["alerted"] and not dropped):
                    new_deals.append((l, m, "price drop" if dropped else "new listing"))
        if first_scan:
            status["note"] = "first scan builds the comp pool; alerts start next scan"
        c.execute("UPDATE watches SET last_scan=?, last_status=? WHERE id=?",
                  (now, json.dumps(status), watch["id"]))
    sent = []
    for l, m, why in new_deals:
        if send_alerts:
            sent += alerts.send(watch, l, m)
        with db.conn() as c:
            c.execute("UPDATE listings SET alerted=1 WHERE watch_id=? AND id=?", (watch["id"], l["id"]))
    return {"watch": watch["name"], "fetched": len(listings), "scored": scored, "rejected": rejected,
            "baseline": base, "status": status, "new_deals": [(l["title"], l["price"], m, why) for l, m, why in new_deals],
            "alerts_sent": sent}


def top_deals(wid=None, limit=50, min_score=0):
    q = "SELECT l.*, w.name AS watch FROM listings l JOIN watches w ON w.id=l.watch_id WHERE l.ok=1 AND l.score>?"
    args = [min_score]
    if wid:
        q += " AND l.watch_id=?"
        args.append(wid)
    q += " AND l.last_seen >= w.last_scan - 3600 ORDER BY l.score DESC LIMIT ?"
    args.append(limit)
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(q, args)]
    for r in rows:
        r["math"] = json.loads(r["math"] or "{}")
    return rows
