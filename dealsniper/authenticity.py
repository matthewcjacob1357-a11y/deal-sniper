"""Authenticity Engine: a layered, explainable fake & noise gate.

Five orthogonal signals, each producing plain-English reason badges with a point
impact on a 0-100 authenticity score:

  S1  Cross-seller visual reuse graph  - the same photo (pHash/dHash) posted by other
      sellers, across every watch and the last 60 days; stock-studio photos on cheap
      "used" peer-to-peer listings.
  S2  Agent QC / warehouse heuristics  - green cutting-mat or flat warehouse-table photo
      borders in a square top-down frame; replica-agent / factory cues in text or URLs.
  S3  Robust price manifold            - log-price robust z-score (median/MAD) against
      clean comps + the retail anchor; "new" items bunched in the lower tail.
      Worn/flawed cheap items are explicitly allowed (thrift steals are real).
  S4  Seller graph & template rings    - one seller with several "new" copies/sizes of
      the same item; word-shingle fingerprints shared by 3+ sellers; generated titles.
  S5  Visual-vs-reference gate         - CLIP + colour similarity to the watch's
      reference photos; wrong models/accessories are filtered as noise.

Verdicts: Verified Lead / Review Carefully / Quarantined: Likely Fake / Filtered: Noise.
Only Verified Lead and Review Carefully listings may become market comps.
"Verified Lead" means "nothing suspicious found", not "authenticated"."""
import math, re, statistics

from . import filters, vision

VERIFIED, REVIEW, QUARANTINE, NOISE = ("Verified Lead", "Review Carefully",
                                       "Quarantined: Likely Fake", "Filtered: Noise")
COMP_OK = (VERIFIED, REVIEW)          # shown as leads
FAKE_PATTERN = ("S1", "S2", "S3", "S4")


def comp_eligible(v):
    """Market comps are stricter than leads: a 'Review Carefully' listing only counts toward
    the market price if its doubts are not fake patterns (e.g. just a weak photo match).
    Seen live: a 5-seller copy-paste ring of 'Gently used' Alpha SVs at $269-288 sat at
    Review and pulled the market estimate to ~$245."""
    if v["verdict"] == VERIFIED:
        return True
    return v["verdict"] == REVIEW and not any(r["impact"] < 0 and r["signal"] in FAKE_PATTERN for r in v["reasons"])
NEWISH = {"New", "New with tags", "New (boutique)", "Like new"}
WORN = {"Flawed", "Used (fair)", "Used - fair", "Worn", "Fair", "Poor"}
PEER = {"Grailed", "Poshmark", "Yahoo JP", "Depop", "Mercari", "eBay", "Craigslist", "Rakuma", "Bunjang",
        "eBay UK", "eBay DE", "eBay FR", "eBay IT"}

AGENT_CUES = re.compile(
    r"(yupoo|weidian|taobao|\b1688\b|pandabuy|cssbuy|kakobuy|superbuy|sugargoo|hagobuy|allchinabuy|cnfans|"
    r"mulebuy|acbuy|oopbuy|litbuy|joyabuy|hoobuy|\bqc\b|qc pics|\bw2c\b|factory direct|wholesale|"
    r"dropship|warehouse stock|\bdm (?:for|me) (?:link|price)\b)", re.I)

REUSE_HAMMING = 6
TOO_CHEAP = 0.30          # of the market price; same line as scoring.confidence's 'usually a scam, fake or wrong item'
REVIEW_CAP = 65           # a too-cheap listing can't score higher than this (= Review Carefully)
TEMPLATE_JACCARD = 0.6


def _r(signal, label, impact, detail=""):
    return {"signal": signal, "label": label, "impact": impact, "detail": detail}


def shingles(title, k=3):
    t = re.sub(r"[\u2010-\u2015]", "-", (title or "").lower())
    words = re.findall(r"[a-z]+|[\u3040-\u30ff\u4e00-\u9fff]+", t)
    words = [w for w in words if len(w) > 1]
    return {" ".join(words[i:i + k]) for i in range(max(1, len(words) - k + 1))} if words else set()


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def robust_stats(prices):
    logs = [math.log(p) for p in prices if p and p > 0]
    if len(logs) < 4:
        return None
    med = statistics.median(logs)
    mad = statistics.median([abs(x - med) for x in logs]) * 1.4826 or 0.05
    return med, max(mad, 0.05)


# ------------------------------------------------------------------ signals
def s1_visual_reuse(l, batch, history):
    out = []
    f = l.get("feat")
    if not f:
        return out
    others = {}
    for o in batch:
        if o is l or not o.get("feat"):
            continue
        if min(vision.hamming(f["phash"], o["feat"]["phash"]), vision.hamming(f["dhash"], o["feat"]["dhash"])) <= REUSE_HAMMING:
            others[(o["platform"], o.get("seller") or o["id"])] = o
    for h in history:
        if h["listing_id"] != l["id"] and vision.hamming(f["phash"], h["phash"]) <= REUSE_HAMMING:
            others.setdefault((h["platform"], h["seller"] or h["listing_id"]), h)
    others.pop((l["platform"], l.get("seller") or l["id"]), None)
    if others:
        # One match on another platform at ~the same price is usually the same person cross-listing.
        cross = [k for k, o in others.items() if k[0] != l["platform"] and o.get("price")
                 and abs(o["price"] - l["price"]) <= 0.08 * l["price"]]
        n = len(others)
        similar = [k for k, o in others.items() if o.get("price") and abs(o["price"] - l["price"]) <= 0.08 * l["price"]]
        if n == 1 and cross:
            out.append(_r("S1", "Cross-posted photo", 0, f"same photo on {cross[0][0]} at a similar price"))
        elif n == 1 and similar:
            out.append(_r("S1", "Same photo on one other listing", -10, "likely a relist or second account; at a similar price"))
        else:
            out.append(_r("S1", f"Photo reused by {n} other seller{'s' if n > 1 else ''}",
                          -50 if n >= 2 else -30,
                          ", ".join(f"{p}:{s}" for p, s in list(others)[:4])))
    return out


def s1_studio(l, market, retail):
    f = l.get("feat")
    if not f or f.get("studio") is None or f["studio"] < 0.8 or l["platform"] not in PEER:
        return []
    anchor = retail or market
    if anchor and l["price"] < 0.5 * anchor:
        return [_r("S1", "Stock/studio photo on a cheap peer listing", -20,
                   f"{int(f['studio']*100)}% flat white border, price {int(100*l['price']/anchor)}% of {'retail' if retail else 'market'}")]
    return [_r("S1", "Studio-style photo", 0, "fine on its own; matters only when cheap")]


def s2_qc(l):
    out = []
    f = l.get("feat")
    if f and f.get("qc") is not None and f["qc"] >= 0.5:
        out.append(_r("S2", "Agent QC-style photo", -35,
                      f"{int(f['qc']*100)}% of the border is a flat green mat / warehouse table"))
    text = " ".join(str(l.get(k) or "") for k in ("title", "extra", "url", "image"))
    m = AGENT_CUES.search(text)
    if m:
        out.append(_r("S2", "Replica-agent / factory cue", -50, f"'{m.group(0)}' in the listing"))
    return out


def s3_price(l, stats, retail, lower_tail_cluster):
    out = []
    newish = l.get("condition") in NEWISH
    flawed = l.get("condition") in WORN
    if retail and newish and l["price"] <= 0.40 * retail:
        like = l.get("condition") == "Like new"
        out.append(_r("S3", f"'{'Like new' if like else 'New'}' at {int(100*l['price']/retail)}% of retail",
                      -25 if like else -35, f"retail ${retail:,.0f}"))
    if stats:
        med, mad = stats
        z = (math.log(l["price"]) - med) / mad
        if z <= -3 and newish:
            out.append(_r("S3", "Far below clean comps for a new item", -20, f"robust z = {z:.1f}"))
        elif z <= -2 and flawed:
            out.append(_r("S3", "Cheap but worn/flawed: plausible thrift steal", 0, f"robust z = {z:.1f}"))
    if l["id"] in lower_tail_cluster:
        out.append(_r("S3", "Bunched with other cheap 'new' listings", -25, lower_tail_cluster[l["id"]]))
    return out


def too_cheap(l, market, score):
    """A person-to-person listing far below the market is never a 'Verified Lead', however clean it looks. Only lowers the
    score to REVIEW_CAP, so this alone never quarantines a real steal. Worn/flawed items and live auctions are left alone."""
    if (not market or score <= REVIEW_CAP or l["platform"] not in PEER or l["price"] >= TOO_CHEAP * market
            or l.get("condition") in WORN or l.get("auction")):
        return []
    return [_r("S3", "Too cheap to trust", REVIEW_CAP - score,
               f"{100 * l['price'] / market:.0f}% of the usual ${market:,.0f}; check photos and seller before buying")]


def lower_tail_clusters(batch, stats, retail):
    """'New' listings in the lower tail whose prices bunch within +/-10% of each other (3+)."""
    cands = []
    for l in batch:
        if l.get("condition") not in NEWISH:
            continue
        low = (retail and l["price"] <= 0.45 * retail) or (
            stats and (math.log(l["price"]) - stats[0]) / stats[1] <= -1.5)
        if low:
            cands.append(l)
    out = {}
    for l in cands:
        near = [o for o in cands if abs(o["price"] - l["price"]) <= 0.10 * l["price"]]
        sellers = {o.get("seller") or o["id"] for o in near}
        if len(near) >= 3:
            out[l["id"]] = f"{len(near)} listings ${min(o['price'] for o in near):,.0f}-${max(o['price'] for o in near):,.0f} from {len(sellers)} seller(s)"
    return out


def s4_seller_template(l, batch, shingle_map, anchor=None):
    out = []
    seller = l.get("seller")
    if seller and l.get("condition") in NEWISH:
        same = [o for o in batch if o.get("seller") == seller and o["platform"] == l["platform"]
                and o.get("condition") in NEWISH]
        cheap = anchor and l["price"] < 0.6 * anchor
        if len(same) >= 3 and cheap:
            out.append(_r("S4", f"Seller has {len(same)} cheap 'new' copies", -35, f"{l['platform']}:{seller}"))
        elif len(same) >= 3:
            out.append(_r("S4", f"Multi-item seller ({len(same)} 'new')", 0, "full-price boutique-style inventory; fine on its own"))
        elif len(same) == 2 and len({o.get("size") for o in same}) == 2:
            out.append(_r("S4", "Same item new in multiple sizes from one seller", -20, f"{l['platform']}:{seller}"))
    mine = shingle_map.get(l["id"])
    if mine and len(mine) >= 3:  # short titles ("Margiela GAT 42") are not fingerprints
        sellers = {(l["platform"], seller or l["id"])}
        for o in batch:
            if o is l:
                continue
            if jaccard(mine, shingle_map.get(o["id"], set())) >= TEMPLATE_JACCARD:
                sellers.add((o["platform"], o.get("seller") or o["id"]))
        if len(sellers) >= 3:
            out.append(_r("S4", f"Templated title shared by {len(sellers)} sellers", -50 if len(sellers) >= 5 else -30,
                          "word-shingle fingerprint match (copy-paste ring)"))
    if "\u2011" in (l.get("title") or ""):
        out.append(_r("S4", "Machine-generated title", -15, "non-breaking hyphens typical of generated listings"))
    return out


def ref_sim(l, refs):
    f = l.get("feat")
    if not refs or not f or f.get("emb") is None:
        return None
    sims = [vision.cos(f["emb"], r["emb"]) for r in refs if r.get("emb") is not None]
    return max(sims) if sims else None


# S5 is calibrated per batch. A studio product shot and a real-world listing photo of
# the same jacket typically score 0.55-0.80 CLIP cosine (measured live on Render on
# 2026-12-11 against the arcteryx.com Alpha SV image), so a fixed cut-off would throw away
# genuine items. Instead a listing must be an outlier versus the other listings that
# passed the text filters, and below an absolute floor.
GATE_DROP, WEAK_DROP, STRONG_GAIN, GATE_FLOOR = 0.18, 0.10, 0.08, 0.62


def s5_reference(l, refs, batch_median=None):
    sim = ref_sim(l, refs)
    if sim is None:
        return [], None
    f = l["feat"]
    m = batch_median if batch_median is not None else 0.75
    csim = max((vision.color_sim(f.get("color"), r.get("color")) or 0) for r in refs)
    out = []
    if sim < min(GATE_FLOOR, m - GATE_DROP):
        out.append(_r("S5", "Doesn't look like the reference", -100, f"CLIP similarity {sim:.2f} (batch median {m:.2f})"))
    elif sim < m - WEAK_DROP:
        out.append(_r("S5", "Weak visual match to reference", -10, f"CLIP similarity {sim:.2f} (batch median {m:.2f})"))
    elif sim >= max(0.80, m + STRONG_GAIN):
        out.append(_r("S5", "Strong visual match to reference", +5, f"CLIP similarity {sim:.2f}"))
    if csim < 0.3:
        out.append(_r("S5", "Different colourway than reference", 0, f"colour overlap {csim:.2f}; fine unless you want that exact colour"))
    return out, round(sim, 3)


# ------------------------------------------------------------------ engine
def assess(batch, watch, history=(), refs=(), comp_prices=(), market=None):
    """batch: listings (dicts) with optional 'feat' (vision features) and 'text_reason'
    from filters.classify. Returns {listing_id: result}."""
    retail = float(watch["retail"]) if watch.get("retail") else None
    cp = sorted(p for p in comp_prices if p)
    anchor = retail or market or (cp[len(cp) // 2] if len(cp) >= 5 else None)
    shingle_map = {l["id"]: shingles(l.get("title")) for l in batch}
    _s = sorted(x for x in (ref_sim(l, refs) for l in batch if not l.get("text_reason")) if x is not None)
    s5_median = _s[len(_s) // 2] if len(_s) >= 5 else None
    # Drop boilerplate shingles most listings share (brand + model + site prefixes), so
    # only unusual copy-pasted phrasing counts as a template fingerprint.
    df = {}
    for sh in shingle_map.values():
        for x in sh:
            df[x] = df.get(x, 0) + 1
    common = {x for x, n in df.items() if n > max(8, 0.2 * len(batch))}
    shingle_map = {k: v - common for k, v in shingle_map.items()}
    pre, results = {}, {}
    # pass 1: everything that doesn't depend on price comps
    for l in batch:
        reasons, hard_fake, noise = [], False, None
        tr = l.get("text_reason") or ""
        if tr.startswith("replica"):
            reasons.append(_r("text", "Replica/rep wording", -60, tr))
            hard_fake = True
        elif tr:
            noise = tr
        reasons += s1_visual_reuse(l, batch, history)
        reasons += s2_qc(l)
        reasons += s4_seller_template(l, batch, shingle_map, anchor)
        r5, rsim = s5_reference(l, refs, s5_median)
        reasons += r5
        if any(r["impact"] <= -100 for r in r5):
            noise = noise or "doesn't match the reference photo"
        if any(r["signal"] == "S2" and r["label"].startswith("Replica-agent") for r in reasons):
            hard_fake = True
        if not l.get("feat"):
            reasons.append(_r("photo", "Photo not analysed", -5, "image missing or unreadable"))
        pre[l["id"]] = (reasons, hard_fake, noise, rsim)
    # comps for S3 = historical clean comps + this batch's listings that survived pass 1
    clean_now = [l["price"] for l in batch if not pre[l["id"]][2] and not pre[l["id"]][1]
                 and 100 + sum(r["impact"] for r in pre[l["id"]][0]) >= 60]
    stats = robust_stats(list(comp_prices) + clean_now)
    tail = lower_tail_clusters([l for l in batch if not pre[l["id"]][2]], stats, retail)
    for l in batch:
        reasons, hard_fake, noise, rsim = pre[l["id"]]
        reasons = reasons + s3_price(l, stats, retail, tail) + s1_studio(l, market, retail)
        score = max(0, min(100, 90 + sum(r["impact"] for r in reasons if r["impact"] > -100)))
        if not noise and not hard_fake:
            cheap = too_cheap(l, market or (math.exp(stats[0]) if stats else None), score)
            reasons, score = reasons + cheap, score + sum(r["impact"] for r in cheap)
        if noise:
            verdict = NOISE
        elif hard_fake or score < 45:
            verdict = QUARANTINE
        elif score < 70:
            verdict = REVIEW
        else:
            verdict = VERIFIED
        results[l["id"]] = {"score": score, "verdict": verdict, "ref_sim": rsim,
                            "reasons": [r for r in reasons if r["impact"] != 0 or r["signal"] in ("S1", "S3", "S5")],
                            "noise": noise}
    return results
