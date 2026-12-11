"""Visual search (upload / image URL) and watch reference images."""
import json, time

import numpy as np

from . import db, images, product_import as pi, vision
from .sources import SOURCES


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
    except Exception:
        raise SearchError("Couldn't read that image (use a JPEG, PNG or WebP under 6 MB).")


def indexed_candidates(days=30, include_quarantined=False):
    since = time.time() - days * 86400
    q = ("SELECT l.watch_id, l.id, l.platform, l.title, l.price, l.condition, l.size, l.url, l.image, l.seller, "
         "l.verdict, l.auth_score, l.reasons, l.score, i.emb, i.phash, i.dhash, i.color "
         "FROM listings l JOIN images i ON i.url = l.image WHERE l.last_seen >= ?")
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
        out.append(r)
    return out


def live_candidates(keywords, brand_slug=None, limit=30):
    """Optional live search: Yahoo JP for the keywords and Poshmark's brand page if a brand
    is given. Photos are analysed on the fly (CLIP capped at `limit`)."""
    got = []
    if keywords:
        try:
            got += SOURCES["yahoojp"]({"query": keywords}, keywords)
        except Exception:
            pass
    if brand_slug:
        try:
            got += SOURCES["poshmark"]({"brand": brand_slug, "query": keywords}, keywords)
        except Exception:
            pass
    out = []
    for l in got[:limit]:
        f = images.features_for(l.get("image"))
        if not f:
            continue
        out.append({**l, "emb": f["emb"], "phash": f["phash"], "dhash": f["dhash"], "color": f["color"],
                    "verdict": "Live (not yet assessed)", "auth_score": None, "reasons": [], "live": True})
    return out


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
