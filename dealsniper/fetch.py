"""Polite HTTP: robots.txt checked per host, one request at a time per host with a
minimum gap, short in-memory cache. Sites that refuse (401/403/429) raise Blocked;
we never retry around a block."""
import gzip, http.client, os, re, threading, time, urllib.error, urllib.parse, urllib.request

from .product_import import Unsafe, check_url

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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
_REDIRECTS = {301, 302, 303, 307, 308}


def require_public_url(url):
    """Raise Blocked unless url is http(s) on a public address."""
    try:
        check_url(url)
    except Unsafe as e:
        raise Blocked(str(e)) from e


def _open(req, timeout=25):
    """GET/POST with redirects disabled so each hop can be re-checked."""
    return _OPENER.open(req, timeout=timeout)


class Robots:
    """robots.txt per RFC 9309 (what Google and Yahoo! JAPAN document): the group for our user agent (else `*`),
    `*` and `$` wildcards, and the LONGEST matching rule wins (Allow on a tie). urllib.robotparser takes the first
    match in file order and treats `*` literally, so it both over-blocks (Yahoo's `Allow: /closedsearch/closedsearch`
    after `Disallow: /closedsearch/`) and under-blocks (`Disallow: /search/*?*s1=`)."""

    def __init__(self, text="", allow_all=False, disallow_all=False):
        self.allow_all, self.disallow_all = allow_all, disallow_all
        self.groups = self._parse(text or "")

    @staticmethod
    def _parse(text):
        groups, agents, rules, last_was_agent = [], [], [], False
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if ":" not in line:
                continue
            k, v = (x.strip() for x in line.split(":", 1))
            k = k.lower()
            if k == "user-agent":
                if not last_was_agent and agents:
                    groups.append((agents, rules))
                    agents, rules = [], []
                agents.append(v.lower())
                last_was_agent = True
            elif k in ("allow", "disallow"):
                last_was_agent = False
                if agents and (v or k == "allow"):
                    rules.append((k == "allow", v))
            else:
                last_was_agent = False if k != "sitemap" else last_was_agent
        if agents:
            groups.append((agents, rules))
        return groups

    @staticmethod
    def _match(pattern, path):
        if not pattern:
            return False
        end = pattern.endswith("$")
        rx = "".join(".*" if ch == "*" else re.escape(ch) for ch in (pattern[:-1] if end else pattern))
        return re.match(rx + ("$" if end else ""), path) is not None

    def rules_for(self, ua):
        token = ua.split("/")[0].strip().lower()
        mine = [r for a, r in self.groups if any(x != "*" and x in token for x in a)]
        if mine:
            return [x for r in mine for x in r]
        return [x for a, r in self.groups if "*" in a for x in r]

    def can_fetch(self, ua, url):
        if self.disallow_all:
            return False
        if self.allow_all:
            return True
        p = urllib.parse.urlsplit(url)
        path = (p.path or "/") + (("?" + p.query) if p.query else "")
        best = None   # (length, allow)
        for allow, pat in self.rules_for(ua):
            if self._match(pat, path) or self._match(urllib.parse.unquote(pat), urllib.parse.unquote(path)):
                cand = (len(pat), allow)
                if best is None or cand[0] > best[0] or (cand[0] == best[0] and allow):
                    best = cand
        return True if best is None else best[1]


def robots_ok(url):
    p = urllib.parse.urlsplit(url)
    base = f"{p.scheme}://{p.netloc}"
    with _lock:
        hit = _robots.get(base)
    if hit is None or time.time() - hit[1] > 86400:
        robots_url = base + "/robots.txt"
        try:
            body = _read_checked(robots_url, {"User-Agent": UA}, 15, 500_000)
            rp = Robots(body.decode("utf-8", "ignore"))
        except urllib.error.HTTPError as e:
            rp = Robots(disallow_all=True) if e.code in (401, 403) else Robots(allow_all=True)
        except Exception:
            rp = Robots(allow_all=True)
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


def _read_checked(url, headers, timeout, max_bytes):
    """GET url, re-validating every redirect hop. Returns response bytes."""
    current = url
    for _ in range(6):
        require_public_url(current)
        req = urllib.request.Request(current, headers=headers)
        try:
            with _open(req, timeout=timeout) as r:
                status = getattr(r, "status", None) or r.getcode()
                if status in _REDIRECTS and r.headers.get("Location"):
                    current = urllib.parse.urljoin(current, r.headers["Location"])
                    continue
                body = r.read(max_bytes + 1) if max_bytes else r.read()
                if max_bytes and len(body) > max_bytes:
                    raise ValueError("response too large")
                if r.headers.get("Content-Encoding") == "gzip":
                    body = _gunzip(body, max_bytes)
                return body
        except urllib.error.HTTPError as e:
            if e.code in _REDIRECTS and e.headers.get("Location"):
                current = urllib.parse.urljoin(current, e.headers["Location"])
                continue
            if e.code in (401, 403, 429):
                raise Blocked(f"HTTP {e.code}")
            raise
    raise Blocked("too many redirects")


def get(url, headers=None, check_robots=True, ttl=TTL, timeout=25, gap=None, max_bytes=None, lane=0):
    """lane > 0 gives a request its own polite queue on the host (used only for image CDNs,
    so a live search keeps at most 2 thumbnail requests in flight per CDN)."""
    now = time.time()
    with _lock:
        c = _cache.get(url)
    if c and now - c[0] < ttl:
        return c[1]
    require_public_url(url)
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
                    body = _read_checked(url, h, timeout, max_bytes)
                    break
                except (http.client.IncompleteRead, EOFError):
                    if attempt == 2:
                        raise
                    time.sleep(MIN_GAP)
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
