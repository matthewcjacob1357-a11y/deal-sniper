"""Zero-shot photo tagging with precomputed CLIP text embeddings (assets/clip_tags.npz).

At runtime this is a single (labels x 512) @ (512,) product against the image embedding the
vision encoder already produced for search, so it costs ~0 RAM/CPU. Tags are softmaxed per
group (category / colour / style / brand) at CLIP's logit scale (100)."""
import os
import numpy as np

from . import taxonomy

PATH = os.path.join(os.path.dirname(__file__), "assets", "clip_tags.npz")
SCALE = 100.0
BRAND_MIN_P = 0.30      # brand must clearly beat the other brands *and* "no visible brand"
BRAND_MARGIN = 0.12
_T = None


def _load():
    global _T
    if _T is None:
        z = np.load(PATH)
        groups, labels, emb = [str(g) for g in z["groups"]], [str(l) for l in z["labels"]], z["emb"].astype(np.float32)
        _T = {g: ([l for gg, l in zip(groups, labels) if gg == g],
                  emb[[i for i, gg in enumerate(groups) if gg == g]]) for g in sorted(set(groups))}
    return _T


def available():
    return os.path.exists(PATH)


def scores(emb, group):
    """[(label, prob, cosine)] sorted by prob for one group."""
    labels, m = _load()[group]
    e = np.asarray(emb, dtype=np.float32)
    e = e / (np.linalg.norm(e) + 1e-8)
    cos = m @ e
    z = SCALE * (cos - cos.max())
    p = np.exp(z) / np.exp(z).sum()
    order = np.argsort(-p)
    return [(labels[i], float(p[i]), float(cos[i])) for i in order]


def tag(emb):
    """Detected descriptors for an image embedding (None if CLIP is unavailable)."""
    if emb is None or not available():
        return None
    cat = scores(emb, "category")
    col = scores(emb, "color")
    sty = scores(emb, "style")
    br = scores(emb, "brand")
    brand = None
    if br[0][0] and br[0][1] >= BRAND_MIN_P and br[0][1] - br[1][1] >= BRAND_MARGIN:
        brand = br[0][0]
    style = sty[0][0] if sty[0][1] >= 0.35 and taxonomy.STYLES[sty[0][0]][1] else None
    return {"category": cat[0][0], "category_p": round(cat[0][1], 3),
            "categories": [(l, round(p, 3)) for l, p, _ in cat[:3]],
            "color": col[0][0] if col[0][1] >= 0.25 else None, "color_p": round(col[0][1], 3),
            "style": style, "brand": brand, "brand_p": round(br[0][1], 3),
            "brands": [(l or "(no visible brand)", round(p, 3)) for l, p, _ in br[:3]]}


def category_of(emb):
    if emb is None or not available():
        return None
    return scores(emb, "category")[0][0]


def describe(t):
    """Human summary, e.g. 'black leather jacket · Saint Laurent?'"""
    if not t:
        return ""
    parts = [taxonomy.COLORS.get(t.get("color") or "", (0, ""))[1], t.get("style") if t.get("style") in ("leather", "suede", "denim", "corduroy", "camo", "plaid", "striped", "quilted", "distressed", "nylon", "wool", "knit") else "", t.get("category") or ""]
    s = " ".join(p for p in parts if p)
    if t.get("brand"):
        s = f"{t['brand']} {s}"
    return s.strip()
