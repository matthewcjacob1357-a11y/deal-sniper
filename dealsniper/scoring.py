"""Comp-based pricing and flip math.

Instead of a fixed max-price filter, every watch keeps a rolling pool of
comparable listings (what passed the noise filter in the last N days, across
all sources). The market baseline is the median of that pool after IQR outlier
trimming; each new listing is scored on discount vs. that median and on the
net profit left after the resale platform's fees and shipping."""
import statistics

# Seller fees on the platform you'd RESELL on (US, checked Dec 2026).
#   pct: commission + payment processing as a fraction of sale price (+ fixed per order)
FEES = {
    "ebay":       {"pct": 0.136,  "fixed": 0.40, "label": "eBay (13.6% + $0.40)"},
    "grailed":    {"pct": 0.09 + 0.0349, "fixed": 0.49, "label": "Grailed (9% + 3.49% + $0.49; 6% under $120)",
                   "tiers": [(120, 0.06 + 0.0349)]},
    "depop":      {"pct": 0.033,  "fixed": 0.45, "label": "Depop (3.3% + $0.45 processing, no selling fee)"},
    "poshmark":   {"pct": 0.20,   "fixed": 0.0,  "label": "Poshmark (20%; $2.95 under $15)"},
    "mercari":    {"pct": 0.10,   "fixed": 0.0,  "label": "Mercari (10%)"},
    "reverb":     {"pct": 0.05 + 0.0319, "fixed": 0.49, "label": "Reverb (5% + 3.19% + $0.49)"},
    "local":      {"pct": 0.0,    "fixed": 0.0,  "label": "Local cash sale (0%)"},
}

PLATFORM_TRUST = {"Grailed": 0.95, "Reverb": 0.95, "eBay": 0.95, "Poshmark": 0.9, "Craigslist": 0.8}
COND_FACTOR = {"New": 1.0, "New with tags": 1.0, "New (boutique)": 0.9, "Like new": 1.0,
               "Gently used": 0.97, "Used - good": 0.95, "Used": 0.93, "Used (fair)": 0.85,
               "Used - fair": 0.85, "Worn": 0.85, "Good": 0.95, "Fair": 0.85, "Poor": 0.7, "Flawed": 0.7, "Not specified": 0.9}
PLATFORM_TRUST.update({p: 0.9 for p in ("eBay UK", "eBay DE", "eBay FR", "eBay IT")})   # eBay guarantee, but imports
PLATFORM_TRUST["Yahoo JP"] = 0.85   # no platform authentication; via a proxy
PLATFORM_TRUST.update({
    "2nd Street USA": 0.95,   # store-graded and authenticated in-house (Japanese chain)
    "VSP": 0.95,              # authenticated luxury consignment
    "Rakuma": 0.82,           # peer-to-peer flea market, no authentication; via a proxy
    "Bunjang": 0.8,           # peer-to-peer; Bunjang Global inspects some categories only
    "Kindal": 0.95,           # Japanese designer resale chain, inspected in-house
    "TreFac Style": 0.93,     # Japanese used-clothing chain, inspected in-house
    "Marrkt": 0.93,           # UK consignment shop, inspected in-house
    "Archive Reloaded": 0.9,  # single US archive seller
})

PLATFORM_TRUST.update({   # read from the owner's saved-search emails (dealsniper/email_alerts.py)
    "The RealReal": 0.95, "Fashionphile": 0.95,   # authenticated consignment
    "Vestiaire": 0.88,                            # authentication is optional on some orders
    "Mercari": 0.85, "Depop": 0.8, "Vinted": 0.8,
})


def landed_cost(listing, watch, country="US"):
    """Extra cost to get an import to the buyer's door (0 for domestic listings): the shipping predictor's
    proxy/forwarder fees + international shipping (by estimated weight and size) + duty/tax for `country`.
    watch.import_ship (if set) overrides the international shipping leg; watch.import_duty the US duty rate."""
    from . import shipping
    if shipping.origin_of(listing) == "us" and not listing.get("import"):
        return 0.0
    q = shipping.quote(listing, country, watch)
    return q["total"] if q else 0.0


def fee_for(platform, sale_price):
    f = FEES.get((platform or "ebay").lower(), FEES["ebay"])
    pct = f["pct"]
    for limit, p in f.get("tiers", []):
        if sale_price < limit:
            pct = p
    fee = sale_price * pct + f["fixed"]
    if platform == "poshmark" and sale_price < 15:
        fee = 2.95
    return round(fee, 2)


def _quantile(sorted_vals, q):
    if not sorted_vals:
        return 0.0
    i = (len(sorted_vals) - 1) * q
    lo, hi = int(i), min(int(i) + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (i - lo)


PLATFORM_LABEL = {"grailed": "Grailed", "poshmark": "Poshmark", "ebay": "eBay", "reverb": "Reverb"}


def comp_pool(rows, watch, min_n=8):
    """Prefer comps from the platform you'll resell on (that's the price you'll get);
    fall back to every platform when it has fewer than min_n listings."""
    label = PLATFORM_LABEL.get((watch.get("resell_platform") or "").lower())
    same = [r["price"] for r in rows if r["platform"] == label]
    return same if label and len(same) >= min_n else [r["price"] for r in rows]


def baseline(prices, ask_to_sale=None):
    """Robust market baseline: median after Tukey-fence trimming, then an
    asking->sold haircut (listings are asks, not sales; default 0.85)."""
    vals = sorted(p for p in prices if p and p > 0)
    if not vals:
        return {"n": 0, "median": None, "ask_median": None, "q1": None, "q3": None, "spread": None, "trimmed": 0}
    q1, q3 = _quantile(vals, 0.25), _quantile(vals, 0.75)
    iqr = q3 - q1
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    kept = [v for v in vals if lo <= v <= hi] if len(vals) >= 4 else vals
    ask = statistics.median(kept)
    hc = 1.0 if ask_to_sale is None else float(ask_to_sale)
    med = ask * hc
    kq1, kq3 = _quantile(kept, 0.25), _quantile(kept, 0.75)
    return {"n": len(kept), "median": round(med, 2), "ask_median": round(ask, 2), "q1": round(kq1, 2),
            "q3": round(kq3, 2), "spread": round((kq3 - kq1) / ask, 3) if ask else None,
            "trimmed": len(vals) - len(kept)}


def confidence(base, listing, override=False):
    """0-1. More comps and a tighter spread = more confidence. Very deep discounts
    (< 30% of median) are usually scams, fakes or the wrong item: penalised."""
    if override:
        c = 0.85
    elif not base["n"] or not base["median"]:
        return 0.0
    else:
        c = min(1.0, base["n"] / 12) ** 0.5
        sp = base["spread"] or 0
        c *= 1.0 if sp <= 0.3 else max(0.4, 1.0 - (sp - 0.3))
    c *= PLATFORM_TRUST.get(listing.get("platform"), 0.85)
    c *= COND_FACTOR.get(listing.get("condition") or "Not specified", 0.9)
    a = listing.get("auction")
    if isinstance(a, dict) and a.get("ends_at"):   # the price is an estimate of where a live auction will end
        c *= 0.85 if a.get("n_comps") else 0.7
    med = base.get("median") or 0
    if med and listing["price"] < 0.30 * med:
        c *= 0.35
    return round(max(0.0, min(1.0, c)), 3)


def score(listing, base, watch, market_override=None):
    """Returns the comp math for one listing (all money in USD)."""
    resale = float(market_override) if market_override else base.get("median")
    if not resale:
        return {"score": 0, "confidence": 0, "market": None}
    sell_on = (watch.get("resell_platform") or "ebay").lower()
    ship_in = listing.get("shipping")
    from . import shipping as _sh
    if _sh.origin_of(listing) in _sh.SELLER_SHIPS:
        ship_in = 0.0   # the seller's stated international shipping is the landed cost's shipping leg
    if ship_in is None and listing.get("import"):
        ship_in = 0.0   # the shipping predictor prices the seller's domestic leg for imports
    ship_in = float(ship_in) if ship_in is not None else float(watch.get("default_ship_in") or 15)
    ship_out = float(watch.get("ship_out") or 15) if sell_on != "local" else 0.0
    cost = listing["price"] + ship_in
    from . import shipping
    q = shipping.quote(listing, "US", watch) if (listing.get("import") or shipping.origin_of(listing) != "us") else None
    landed = q["total"] if q else 0.0
    cost += landed
    fees = fee_for(sell_on, resale)
    net = resale - fees - ship_out - cost
    discount = 1 - listing["price"] / resale
    conf = confidence(base, listing, override=bool(market_override))
    raw = 0.55 * min(1.0, max(0.0, discount) / 0.40) + 0.45 * min(1.0, max(0.0, net / cost if cost else 0) / 0.50)
    return {
        "market": round(resale, 2), "discount": round(discount, 3), "cost": round(cost, 2),
        "fees": fees, "ship_out": ship_out, "import_cost": round(landed, 2), "ship": shipping.summary(q), "net_profit": round(net, 2),
        "roi": round(net / cost, 3) if cost else 0.0, "confidence": conf,
        "score": round(100 * raw * conf, 1), "sell_on": sell_on,
    }


def is_alert(s, watch):
    return (s.get("score", 0) > 0
            and s["discount"] >= float(watch.get("min_discount") or 0.2)
            and s["net_profit"] >= float(watch.get("min_profit") or 25)
            and s["confidence"] >= float(watch.get("min_confidence") or 0.45))
