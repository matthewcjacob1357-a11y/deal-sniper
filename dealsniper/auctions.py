"""Live auctions (Yahoo! Auctions Japan): time left and an estimated final price.

A live auction's current bid is not what it will sell for. Each auction listing carries
listing['auction'] = {bid, bids, watchers, ends_at, buy_now} (USD, epoch seconds) from the scraper, and
`apply()` replaces listing['price'] with an estimated final price, so the price filters, the flip math, the
landed-cost predictor (duty is charged on the item value) and the Authenticity Engine's price checks all
work on what the buyer would actually pay. The current bid stays in listing['auction']['bid'].

The estimate, all in USD:
1. Momentum: the current bid plus an uplift that grows with activity (bids, and watchers at a quarter weight,
   on a log scale) and with time left. Even in the last hour about half of the uplift remains (most Yahoo
   bidding happens in the closing minutes, and late bids extend the auction).
2. Comparable sales: Yahoo's own closed-auction results for the same search (robots-allowed, one cached
   request per query every 6 h), after the watch's keyword/noise filter. Competitive auctions (2+ bids) are
   preferred; fixed-price sales fill in when there are fewer than 3. When the comps' median is above the
   momentum estimate, the estimate is pulled toward it: more strongly with more time left and more interest.
   Comps never pull an estimate down below momentum (bidding already above the usual price is real demand).
3. A buy-now price caps everything; nothing is ever below the current bid.
The result comes with a low-high range and a one-line basis that the UI shows on hover.
Pure functions; no network, no RAM to speak of.
"""
import math, statistics, time

MIN_COMPS = 3
COMP_DAYS = 120


def info(listing):
    a = listing.get("auction")
    return a if isinstance(a, dict) and a.get("ends_at") else None


def seconds_left(listing, now=None):
    a = info(listing)
    if not a:
        return None
    return float(a["ends_at"]) - (now or time.time())


def momentum(bid, bids, watchers, hours):
    """Current bid -> expected final from bidding activity and time left alone."""
    hours = max(0.0, hours)
    if bids <= 0:   # no bids yet: usually ends at the start price or unsold; watchers hint at some lift
        uplift = 0.15 * min(1.0, watchers / 20) * min(1.0, 0.3 + hours / 24)
    else:
        heat = math.log1p(bids + watchers / 4)
        uplift = (0.06 + 0.11 * heat) * (0.45 + 0.55 * min(1.0, hours / 48))
    return bid * (1 + min(uplift, 1.5))


def comp_prices(closed, watch=None, now=None, days=COMP_DAYS):
    """Closed-auction results -> (USD prices, kind) after the watch's text filter. kind: 'auction' | 'sold' | ''."""
    if not closed:
        return [], ""
    from . import filters
    now = now or time.time()
    keep = []
    for c in closed:
        if c.get("ended_at") and now - c["ended_at"] > days * 86400:
            continue
        if watch:
            ok, _ = filters.classify({"title": c.get("title") or "", "price": c.get("price"), "platform": "Yahoo JP",
                                      "condition": c.get("condition") or ""}, watch)
            if not ok:
                continue
        keep.append(c)
    auc = [c["price"] for c in keep if c.get("auction") and c.get("price")]
    if len(auc) >= MIN_COMPS:
        return auc, "auction"
    sold = [c["price"] for c in keep if c.get("price")]
    return (sold, "sold") if len(sold) >= MIN_COMPS else ([], "")


def _trimmed_median(prices):
    vals = sorted(p for p in prices if p and p > 0)
    if len(vals) >= 5:   # drop the cheapest and dearest fifth (lookalikes, archive pieces)
        k = len(vals) // 5
        vals = vals[k:len(vals) - k]
    return statistics.median(vals) if vals else None


def estimate(a, now=None, comps=(), comp_kind=""):
    """a = listing['auction'] -> {est, low, high, basis, ended, secs_left, n_comps, comp_median}."""
    now = now or time.time()
    bid = float(a.get("bid") or 0)
    bids, watchers = int(a.get("bids") or 0), int(a.get("watchers") or 0)
    secs = float(a["ends_at"]) - now
    hours = secs / 3600
    buy_now = a.get("buy_now")
    if secs <= 0:
        return {"est": round(bid, 2), "low": round(bid, 2), "high": round(bid, 2), "ended": True, "secs_left": 0,
                "n_comps": 0, "comp_median": None, "basis": "auction ended at the last scan's bid"}
    est = momentum(bid, bids, watchers, hours)
    parts = [f"bid ${bid:,.0f}", f"{bids} bid{'s' if bids != 1 else ''}", f"{watchers} watching", f"{_left(secs)} left"]
    med = _trimmed_median(comps) if comps else None
    if med and med > est:
        interest = min(1.0, (bids + watchers / 5) / 10)
        w = 0.25 + 0.45 * min(1.0, hours / 72) + 0.2 * interest
        if bids == 0 and watchers < 3:
            w *= 0.5
        est += min(0.9, w) * (med - est)
    if med:
        parts.append(f"{len(comps)} {'closed auctions' if comp_kind == 'auction' else 'Yahoo sales'} median ${med:,.0f}")
    lo, hi = max(bid, est * 0.85), est * (1.2 if bids or med else 1.1)
    if buy_now:
        est, lo, hi = min(est, buy_now), min(lo, buy_now), min(hi, buy_now)
        parts.append(f"buy-now ${buy_now:,.0f}")
    est, lo = max(est, bid), max(lo, bid)
    return {"est": round(est, 2), "low": round(lo, 2), "high": round(max(hi, est), 2), "ended": False,
            "secs_left": int(secs), "n_comps": len(comps), "comp_median": round(med, 2) if med else None,
            "basis": " · ".join(parts)}


def apply(listings, comps=(), comp_kind="", now=None):
    """Set price = estimated final for every live-auction listing (in place). Safe to call twice: the bid is kept."""
    now = now or time.time()
    for l in listings:
        a = info(l)
        if not a:
            continue
        e = estimate(a, now, comps, comp_kind)
        a.update(est=e["est"], low=e["low"], high=e["high"], basis=e["basis"], n_comps=e["n_comps"],
                 comp_median=e["comp_median"], estimated_at=now)
        l["price"] = e["est"]
    return listings


def annotate(rows, now=None):
    """Display/JSON fields on rows loaded from the DB or a live search: secs_left (int, None for non-auctions,
    0 once ended) and ended. In place."""
    now = now or time.time()
    for r in rows:
        a = info(r)
        if a is None:
            r["auction"] = None
            continue
        s = float(a["ends_at"]) - now
        a["secs_left"] = max(0, int(s))
        a["ended"] = s <= 0
        a["left"] = "ended" if s <= 0 else _left(s)
    return rows


def ends_value(row, now=None):
    """Sort key for 'Ending soon': seconds left for a live auction, None (sorted last) otherwise."""
    s = seconds_left(row, now)
    return s if s is not None and s > 0 else None


def _left(secs):
    secs = max(0, int(secs))
    d, h, m = secs // 86400, secs % 86400 // 3600, secs % 3600 // 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{max(1, m)}m"
