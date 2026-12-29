"""Is a listing still for sale? Hides ended auctions and sold / deleted items everywhere listings are shown.

Three layers:
1. A live auction carries its end time (listings.ends_at), so it leaves every surface the second it closes: `live_sql()`
   is part of each query. No network, and it works right after the free server wakes up.
2. The scrapers skip results that a marketplace's search page marks as sold.
3. `loop()` re-reads the item pages of stored listings in the background (robots-checked, one request at a time per host
   through fetch.get) and records listings.gone = 'sold' | 'ended' | 'removed'. The deal feed goes first, then what
   Image Search can still find. A listing merely missing from one scan is never treated as sold.

Rows are hidden, not deleted: a sold item's price is still a good market comp, and Saved / the deal page can say "Sold".
Only another check of the item page brings a listing back (some shops keep sold items in their search results).
"""
import collections, json, logging, os, re, sys, threading, time, traceback, urllib.error

from . import db, memory
from .fetch import Blocked, get
from .sources import SHOPIFY_SHOPS

log = logging.getLogger("dealsniper.availability")
LABELS = {"sold": "Sold", "ended": "Ended", "removed": "No longer listed"}
FEED_EVERY = 2 * 3600        # re-check listings shown in the deal feed this often
INDEX_EVERY = 24 * 3600      # everything else Image Search can find
GONE_EVERY = 12 * 3600       # hidden listings that scans still return (relisted?)
INDEX_DAYS = 30              # how far back search.indexed_candidates looks
ON_DEMAND_EVERY = 3600       # listings a visitor is looking at (Saved, deal page)
COOLDOWN = 3600              # leave a marketplace alone this long after it refuses a request
BATCH = 40
MAX_404 = 10                 # this many fresh listings in a row "not found" on one site = its links changed, not sales

_SHOPS = {**{s["platform"]: s["base"] for s in SHOPIFY_SHOPS.values()},
          "2nd Street USA": "https://ec.2ndstreetusa.com", "VSP": "https://www.vspconsignment.com"}
_URLS = [(p, re.compile(rx + r"\Z")) for p, rx in {
    "Grailed": r"https://www\.grailed\.com/listings/\d+",
    "Poshmark": r"https://poshmark\.com/listing/[0-9a-f]{24}",
    "Yahoo JP": r"https://auctions\.yahoo\.co\.jp/jp/auction/\w{5,20}",
    "Rakuma": r"https://item\.fril\.jp/[0-9a-f]{32}",
    "Bunjang": r"https://globalbunjang\.com/product/\d+",
    "TreFac Style": r"https://www\.trefac\.jp/store/\d+/c\d+/",
    **{p: re.escape(base) + r"/products/[\w%.-]{1,200}" for p, base in _SHOPS.items()}}.items()]
# Search pages seen to mark (or leave out) sold items: a listing in a fresh scan of these needs no check of its own.
_SCAN_PROVES_LIVE = {"Grailed", "Poshmark", "Yahoo JP", "Rakuma", "Kindal"}

_want = collections.OrderedDict()   # urls visitors are looking at, checked before anything else
_seen = collections.OrderedDict()   # url -> (status, time): also covers saved live-search results that are in no watch
_cooldown, _missing = {}, collections.Counter()
_lock = threading.Lock()
STATE = {"s": "off", "at": 0.0, "thread": None}             # what loop() is doing, shown by /api/listing_status and /healthz
HARD_MB = 460                    # stop reading pages above this (the free instance dies at 512)


# ------------------------------------------------------------------ what the pages say
def platform_of(url):
    """The marketplace whose item page `url` is, or None when it can't be checked."""
    return next((p for p, rx in _URLS if rx.match(url or "")), None)


def _offer(html):
    """'live' / 'sold' from the page's own schema.org Product, None when it has none."""
    for m in re.finditer(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", html, re.S):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        for x in d if isinstance(d, list) else [d]:
            if not isinstance(x, dict) or x.get("@type") != "Product":
                continue
            offers = x.get("offers") or {}
            for o in offers if isinstance(offers, list) else [offers]:
                a = str(o.get("availability") or "").rsplit("/", 1)[-1] if isinstance(o, dict) else ""
                if a in ("InStock", "LimitedAvailability"):
                    return "live"
                if a in ("OutOfStock", "SoldOut", "Discontinued"):
                    return "sold"
    return None


def parse(platform, body):
    """Item page -> 'live' | 'sold' | 'ended' | None (the page doesn't say)."""
    if platform in _SHOPS:              # Shopify /products/<handle>.js
        try:
            return {True: "live", False: "sold"}.get(json.loads(body).get("available"))
        except (ValueError, AttributeError):
            return None
    if platform == "Rakuma" and re.search(r'class="soldout-section"', body):
        return "sold"                   # its schema.org data keeps saying InStock after a sale
    if platform == "Yahoo JP":
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', body, re.S)
        try:
            s = json.loads(m.group(1))["props"]["pageProps"]["initialState"]["item"]["detail"]["item"]["status"]
        except (AttributeError, ValueError, KeyError, TypeError):
            return None
        return "live" if s == "open" else "ended" if s in ("closed", "cancelled") else None
    return _offer(body)


def fetch_status(url, timeout=25):
    """'live' | 'sold' | 'ended' | 'removed' | None (unknown). Raises Blocked when the marketplace refuses."""
    platform = platform_of(url)
    if not platform:
        return None
    try:
        body = get(url + (".js" if platform in _SHOPS else ""), timeout=timeout, ttl=0, max_bytes=6_000_000)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):        # Yahoo answers 404 for every closed auction
            return "ended" if platform == "Yahoo JP" else "removed"
        return None
    return parse(platform, body.decode("utf-8", "ignore"))


# ------------------------------------------------------------------ storage
def live_sql(alias="", now=None):
    """SQL condition: not known to be sold, and not an auction whose end time has passed."""
    return f"({alias}gone IS NULL AND ({alias}ends_at IS NULL OR {alias}ends_at > {float(now or time.time()):.0f}))"


def state(row, now=None):
    """'sold' | 'ended' | 'removed' | None for a listing row."""
    if row.get("gone"):
        return row["gone"]
    ends = row.get("ends_at") or (row["auction"].get("ends_at") if isinstance(row.get("auction"), dict) else None)
    return "ended" if ends and float(ends) <= (now or time.time()) else None


def record(url, status, now=None):
    now = now or time.time()
    with _lock:
        _seen[url] = (status, now)
        _seen.move_to_end(url)
        while len(_seen) > 2000:
            _seen.popitem(last=False)
    with db.conn() as c:
        if status is None:              # couldn't tell: keep what we knew, try again next round
            c.execute("UPDATE listings SET checked_at=? WHERE url=?", (now, url))
        elif status == "live":
            c.execute("UPDATE listings SET gone=NULL, gone_at=NULL, checked_at=? WHERE url=?", (now, url))
        else:
            c.execute("UPDATE listings SET gone=?, gone_at=COALESCE(gone_at, ?), checked_at=? WHERE url=?", (status, now, now, url))


def check(url, fresh=False, now=None):
    """Read one item page and store the answer. fresh = a scan returned it within hours (see MAX_404)."""
    now, platform = now or time.time(), platform_of(url)
    if not platform or _cooldown.get(platform, 0) > now:
        return None
    try:
        status = fetch_status(url)
    except Blocked as e:
        _cooldown[platform] = now + COOLDOWN
        log.warning("availability: %s refused (%s), pausing its checks", platform, e)
        return None
    except Exception as e:              # network trouble: unknown
        log.info("availability: %s %s", platform, type(e).__name__)
        status = None
    if status in ("live", "sold"):
        _missing[platform] = 0
    elif status and fresh:
        _missing[platform] += 1
        if _missing[platform] > MAX_404:
            log.warning("availability: %s item links all return 404; not hiding any", platform)
            status = None
    record(url, status, now)
    return status


# ------------------------------------------------------------------ what to check next
def due(limit=BATCH, now=None):
    """[(url, fresh)] to check now, most visible first, marketplaces interleaved so no host gets a burst."""
    now = now or time.time()
    with db.conn() as c:
        rows = c.execute(
            "SELECT l.url, l.platform, l.last_seen, l.checked_at, l.gone, l.ok, l.score, w.last_scan FROM listings l "
            "JOIN watches w ON w.id=l.watch_id WHERE l.last_seen>=? AND (l.ends_at IS NULL OR l.ends_at>?) "
            "AND COALESCE(l.verdict,'')<>'Filtered: Noise' AND COALESCE(l.checked_at,0)<?",
            (now - INDEX_DAYS * 86400, now, now - FEED_EVERY)).fetchall()
    best = {}
    for r in rows:
        if _cooldown.get(r["platform"], 0) > now or platform_of(r["url"]) != r["platform"]:
            continue
        seen, checked = r["last_seen"] or 0, r["checked_at"] or 0
        if r["gone"]:
            if seen <= checked or now - checked < GONE_EVERY:
                continue
            tier = 2
        else:
            feed = r["ok"] and (r["score"] or 0) > 0 and seen >= (r["last_scan"] or 0) - 3600
            missed = seen < (r["last_scan"] or 0) - 1      # not in the newest scan: may have just sold, so look now
            known = max(seen, checked) if r["platform"] in _SCAN_PROVES_LIVE and not (feed and missed) else checked
            if now - known < (FEED_EVERY if feed else INDEX_EVERY):
                continue
            tier = 0 if feed else 1
        key = (tier, checked, -(r["score"] or 0))
        if r["url"] not in best or key < best[r["url"]][0]:
            best[r["url"]] = (key, r["platform"], now - seen < 6 * 3600)
    turn, order = collections.Counter(), []
    for url, (key, platform, fresh) in sorted(best.items(), key=lambda x: x[1][0]):
        order.append((key[0], turn[key[0], platform], url, fresh))
        turn[key[0], platform] += 1
    order.sort(key=lambda x: x[:2])
    return [(url, fresh) for _, _, url, fresh in order[:limit]]


def want(url):
    """A visitor is looking at this listing: check it next. False when there is nothing (new) to check."""
    platform = platform_of(url)
    with _lock:
        if not platform or _cooldown.get(platform, 0) > time.time() or (url in _seen and time.time() - _seen[url][1] < ON_DEMAND_EVERY):
            return False
        if url not in _want and len(_want) >= 100:
            return False
        _want[url] = True
    return True


def statuses(urls, now=None):
    """{url: 'live' | 'sold' | 'ended' | 'removed' | None} plus how many are queued for a check (Saved page)."""
    now, urls = now or time.time(), list(dict.fromkeys(urls))
    out, pending = dict.fromkeys(urls), 0
    with _lock:
        out.update({u: _seen[u][0] for u in urls if u in _seen})
    if urls:
        with db.conn() as c:
            rows = c.execute(f"SELECT url, gone, ends_at, checked_at FROM listings WHERE url IN ({','.join('?' * len(urls))})", urls).fetchall()
        for r in rows:
            out[r["url"]] = state(r, now) or out[r["url"]] or ("live" if r["checked_at"] else None)
    for u in urls:
        if out[u] in (None, "live") and want(u):
            pending += 1
    return out, pending


def drop_gone(rows):
    """Live search results minus the ones already known to be sold."""
    urls = list({r["url"] for r in rows if r.get("url")})
    if not urls:
        return rows
    with db.conn() as c:
        gone = {r["url"] for r in c.execute(f"SELECT url FROM listings WHERE gone IS NOT NULL AND url IN ({','.join('?' * len(urls))})", urls)}
    return [r for r in rows if r.get("url") not in gone]


# ------------------------------------------------------------------ background loop
def _set(s):
    STATE.update(s=s, at=time.time())


def checker():
    """What the loop is doing. Stuck on one step for a minute: also the functions it is in (names only, no data)."""
    s, thread = STATE["s"], STATE["thread"]
    if thread is None:
        return s
    if not thread.is_alive():
        return f"{s} (thread stopped)"
    age = time.time() - STATE["at"]
    if age < 60:
        return s
    frame = sys._current_frames().get(thread.ident)
    where = [f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in traceback.extract_stack(frame)[-6:]] if frame else []
    return f"{s} for {age:.0f}s in {' > '.join(where)}"


def _room(tight):
    """(may read a page, seconds to wait after it). A page needs a few MB, so high memory slows checks, not stops them:
    this process can idle above the photo-analysis limit for hours."""
    if not tight():
        return True, 4
    return (memory.trim() or 0) < HARD_MB, 15


def loop(should_pause=lambda: False, tight=lambda: False, delay=20, idle=60, sleep=time.sleep):
    STATE["thread"] = threading.current_thread()
    _set("starting")
    log.warning("availability: loop started")
    sleep(delay)                        # let the boot settle, then catch up on whatever sold while the server slept
    queue, refill = collections.deque(), 0
    while True:
        try:
            if should_pause():
                _set("waiting for a search")
                sleep(5)
                continue
            ok, gap = _room(tight)
            if not ok:
                _set("waiting for memory")
                sleep(gap)
                continue
            with _lock:
                item = (_want.popitem(last=False)[0], False) if _want else None
            if not item:
                if not queue and time.time() >= refill:
                    _set("choosing what to check")
                    t0 = time.time()
                    queue.extend(due())
                    log.warning("availability: %d to check, chosen in %.1fs", len(queue), time.time() - t0)
                    refill = time.time() + (0 if queue else idle)
                item = queue.popleft() if queue else None
            _set(f"checking {platform_of(item[0])}" if item else "idle")
            if item:
                check(*item)
            sleep(gap if item else 2)
        except Exception as e:
            log.warning("availability loop: %s", e)
            _set(f"error: {type(e).__name__}")
            queue.clear()
            sleep(idle)


def stats():
    with db.conn() as c:
        hidden = {r["gone"]: r["n"] for r in c.execute("SELECT gone, COUNT(*) AS n FROM listings WHERE gone IS NOT NULL GROUP BY gone")}
        ended = c.execute("SELECT COUNT(*) AS n FROM listings WHERE gone IS NULL AND ends_at<=?", (time.time(),)).fetchone()["n"]
        checked = c.execute("SELECT COUNT(*) AS n FROM listings WHERE checked_at>=?", (time.time() - 86400,)).fetchone()["n"]
    return {"hidden": hidden, "auctions_ended": ended, "checked_24h": checked, "queued": len(_want), "state": checker(),
            "paused": sorted(p for p, t in _cooldown.items() if t > time.time())}
