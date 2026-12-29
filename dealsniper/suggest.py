"""Search-bar autofill: the words a visitor can pick from while typing (templates/_suggest.html ranks them in the browser).

`vocabulary()` is static (brands with short and Japanese names, their models, garments) and built once.
`live_counts()` counts current deals per brand and per garment, so a suggestion can say how many listings it finds
right now; it is cached for a few minutes and reads only titles, so it stays cheap on the 512 MB box."""
import threading, time
from functools import lru_cache

from . import availability, db, query, taxonomy

# Garments worth suggesting after a brand ("Rick Owens " -> "Rick Owens jacket"), most searched first
AFTER_BRAND = ("jacket", "hoodie", "sneakers", "t-shirt", "boots", "jeans", "pants", "sweater", "coat", "bag", "shorts", "shirt")
TTL = 600


def _aliases(*texts):
    out = []
    for t in texts:
        for a in [t, *query.SYN.get(query._key(t), [])]:
            n = query.norm(a)
            if n and n not in out:
                out.append(n)
    return out


@lru_cache(maxsize=1)
def vocabulary():
    """[{t: text to fill in, k: brand|model|item, a: normalized names it answers to, b: brand of a model}]"""
    items = []
    for b, v in taxonomy.BRANDS.items():
        names = [a for a in v[0] if a not in taxonomy.MODEL_ALIASES]
        items.append({"t": b, "k": "brand", "a": _aliases(b, *names) + ([v[3]] if v[3] else [])})
        for m in v[0]:
            if m in taxonomy.MODEL_ALIASES and m not in ("xt6", "y3", "essentials"):
                jp = query.MODELS_JP.get(m)
                items.append({"t": f"{b} {m}", "k": "model", "b": b,
                              "a": _aliases(m, f"{b} {m}") + ([jp] if jp else [])})
    seen = set()
    for k, v in taxonomy.CATEGORIES.items():
        for word in (k, v[1]):
            w = query.norm(word)
            if w in seen:
                continue
            seen.add(w)
            items.append({"t": word, "k": "item", "a": _aliases(word) + ([v[2]] if v[2] and word == k else [])})
    for word in AFTER_BRAND:
        if query.norm(word) not in seen:
            seen.add(query.norm(word))
            items.append({"t": word, "k": "item", "a": _aliases(word)})
    return items


_lock, _cache = threading.Lock(), {"at": 0.0, "v": None}


def live_counts():
    """{normalized brand or garment: number of current deals} from the titles of today's deals (cached TTL seconds)."""
    with _lock:
        if _cache["v"] is not None and time.time() - _cache["at"] < TTL:
            return _cache["v"]
    counts = {}
    try:
        with db.conn() as c:
            rows = c.execute("SELECT l.title FROM listings l JOIN watches w ON w.id=l.watch_id WHERE l.ok=1 AND l.score>0 "
                             f"AND {availability.live_sql('l.')} AND l.last_seen >= w.last_scan - 3600 ORDER BY l.score DESC LIMIT 1500").fetchall()
        for r in rows:
            t = r["title"] or ""
            for key in {taxonomy.find_brand(t), taxonomy.find_category(t)} - {None}:
                counts[key] = counts.get(key, 0) + 1
    except Exception:
        counts = {}
    with _lock:
        _cache.update(at=time.time(), v=counts)
    return counts


def payload(watches=()):
    """What the browser loads once per page: the vocabulary with live counts, plus the visitor's watches."""
    n = live_counts()
    items = [dict(i, n=n.get(i["t"], 0)) for i in vocabulary()]
    ws = [{"t": w["name"], "id": w["id"], "a": [query.norm(w["name"]), *([query.norm(w["query"])] if w.get("query") else [])]}
          for w in watches if w.get("name")]
    return {"items": items, "watches": ws, "after": list(AFTER_BRAND)}
