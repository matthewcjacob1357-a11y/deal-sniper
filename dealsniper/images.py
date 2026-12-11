"""Fetch listing / reference images politely and cache their visual features in the DB."""
import json, time, urllib.parse

from . import db, vision
from .fetch import Blocked, get

IMG_GAP = 0.6  # seconds between requests to the same image CDN


def small_url(url):
    """Ask CDNs for a small rendition (faster, less RAM)."""
    if not url:
        return url
    if "poshmark" in url or "cloudfront.net" in url:
        return url.replace("/m_", "/s_")
    if "grailed.com" in url and "?" not in url:
        return url + "?w=400"
    return url


def _row_to_feat(r):
    return {"phash": r["phash"], "dhash": r["dhash"], "color": json.loads(r["color"] or "null"),
            "studio": r["studio"], "qc": r["qc"], "aspect": r["aspect"], "emb": vision.from_bytes(r["emb"]),
            "thumb": r["thumb"]}


def cached(url):
    with db.conn() as c:
        r = c.execute("SELECT * FROM images WHERE url=?", (url,)).fetchone()
    if r and not r["error"]:
        return _row_to_feat(r)
    return None


def store(url, f, error=None):
    with db.conn() as c:
        c.execute("""INSERT INTO images(url, phash, dhash, color, studio, qc, aspect, emb, thumb, fetched_at, error)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET phash=excluded.phash,
                     dhash=excluded.dhash, color=excluded.color, studio=excluded.studio, qc=excluded.qc,
                     aspect=excluded.aspect, emb=excluded.emb, thumb=excluded.thumb, fetched_at=excluded.fetched_at,
                     error=excluded.error""",
                  (url, f and f["phash"], f and f["dhash"], f and json.dumps(f["color"]), f and f["studio"],
                   f and f["qc"], f and f["aspect"], f and vision.to_bytes(f.get("emb")), f and f["thumb"],
                   time.time(), error))


def features_for(url, want_clip=True, refresh=False, gap=IMG_GAP, timeout=20, lane=0):
    """Features for an image URL (cached). Returns None if the image can't be fetched."""
    if not url:
        return None
    if not refresh:
        f = cached(url)
        if f and (f["emb"] is not None or not want_clip or not vision.clip_available()):
            return f
    try:
        data = get(small_url(url), ttl=0, timeout=timeout, gap=gap, lane=lane, max_bytes=vision.MAX_BYTES,
                   headers={"Accept": "image/avif,image/webp,image/jpeg,image/*"})
        f = vision.features(data, want_clip=want_clip)
    except (Blocked, Exception) as e:  # broken/truncated images are just skipped
        store(url, None, error=f"{type(e).__name__}")
        return None
    store(url, f)
    return f


def features_from_bytes(data, want_clip=True):
    return vision.features(data, want_clip=want_clip)
