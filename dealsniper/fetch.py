"""Polite HTTP: robots.txt checked per host, one request at a time per host with a
minimum gap, short in-memory cache. Sites that refuse (401/403/429) raise Blocked;
we never retry around a block."""
import gzip, http.client, os, threading, time, urllib.error, urllib.parse, urllib.request, urllib.robotparser

UA = os.environ.get(
    "DS_USER_AGENT",
    "DealSniper/0.1 (+https://github.com/matthewcjacob1357-a11y/deal-sniper; personal resale research)")
MIN_GAP = float(os.environ.get("DS_HOST_GAP_SEC", "3"))
TTL = int(os.environ.get("DS_CACHE_SEC", "240"))
CACHE_MAX_BYTES = int(os.environ.get("DS_CACHE_MAX_BYTES", str(12 * 1024 * 1024)))   # page cache, 512 MB box
CACHE_ITEM_MAX = 2 * 1024 * 1024

_cache, _robots, _host_last, _host_locks = {}, {}, {}, {}
_lock = threading.Lock()


class Blocked(Exception):
    """Source refused the request or robots.txt disallows it."""


def robots_ok(url):
    p = urllib.parse.urlsplit(url)
    base = f"{p.scheme}://{p.netloc}"
    with _lock:
        hit = _robots.get(base)
    if hit is None or time.time() - hit[1] > 86400:
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(base + "/robots.txt", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=15) as r:
                rp.parse(r.read().decode("utf-8", "ignore").splitlines())
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                rp.disallow_all = True
            else:
                rp.allow_all = True
        except Exception:
            rp.allow_all = True
        hit = (rp, time.time())
        with _lock:
            _robots[base] = hit
    return hit[0].can_fetch(UA, url)


def _gunzip(body, max_bytes=None):
    """gzip.decompress with an output cap (no decompression bombs)."""
    import zlib
    cap = max_bytes or 25_000_000
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(body, cap + 1)
    if len(out) > cap:
        raise ValueError("response too large")
    return out


def get(url, headers=None, check_robots=True, ttl=TTL, timeout=25, gap=None, max_bytes=None, lane=0):
    """lane > 0 gives a request its own polite queue on the host (used only for image CDNs,
    so a live search keeps at most 2 thumbnail requests in flight per CDN)."""
    now = time.time()
    with _lock:
        c = _cache.get(url)
    if c and now - c[0] < ttl:
        return c[1]
    if check_robots and not robots_ok(url):
        raise Blocked("robots.txt disallows " + urllib.parse.urlsplit(url).path)
    host = urllib.parse.urlsplit(url).netloc + (f"#{lane}" if lane else "")
    with _lock:
        hl = _host_locks.setdefault(host, threading.Lock())
    with hl:
        wait = (MIN_GAP if gap is None else gap) - (time.time() - _host_last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        h = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8", "Accept-Encoding": "gzip"}
        h.update(headers or {})
        try:
            for attempt in (1, 2):  # one retry for a dropped connection, never for a refusal
                try:
                    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                        body = r.read(max_bytes + 1) if max_bytes else r.read()
                        if max_bytes and len(body) > max_bytes:
                            raise ValueError("response too large")
                        if r.headers.get("Content-Encoding") == "gzip":
                            body = _gunzip(body, max_bytes)
                    break
                except (http.client.IncompleteRead, EOFError):
                    if attempt == 2:
                        raise
                    time.sleep(MIN_GAP)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429):
                raise Blocked(f"HTTP {e.code}")
            raise
        finally:
            _host_last[host] = time.time()
    if ttl <= 0:
        return body
    if len(body) > CACHE_ITEM_MAX:
        return body
    with _lock:
        _cache[url] = (time.time(), body)
        total = sum(len(v[1]) for v in _cache.values())
        if len(_cache) > 120 or total > CACHE_MAX_BYTES:   # bounded: oldest pages go first
            for k in sorted(_cache, key=lambda k: _cache[k][0]):
                if len(_cache) <= 60 and total <= CACHE_MAX_BYTES // 2:
                    break
                total -= len(_cache.pop(k)[1])
    return body
