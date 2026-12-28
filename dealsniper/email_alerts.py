"""Listings from the owner's own saved-search emails (Vestiaire, The RealReal, Mercari, eBay ...).

Some marketplaces refuse automated visits but will email you new matches. A small Google Apps Script in the owner's
Gmail (build_script) sends each alert email to POST /email-alerts/ingest; this module reads the listings out of it and
stores them. Every watch scan then picks up the stored listings that name its brand and item (for_watch), so they go
through the same noise filter, Authenticity Engine, flip math, alerts and pages as every other source.

The app never gets access to the mailbox, and the email itself is not stored. The feed is public, so nothing personal may
reach it: listing links are rebuilt from the item id, click-tracking links are never shown, and photo URLs lose any query
that is not plain resizing. The listing pages themselves are never requested (those sites refuse it)."""
import datetime, email, email.policy, email.utils, hashlib, json, os, re, secrets, time, urllib.error, urllib.parse, urllib.request

from bs4 import BeautifulSoup, NavigableString

from . import db, filters, sources, taxonomy
from .fetch import UA, _REDIRECTS, _open, require_public_url, robots_ok

LOCATION = "Email alert"        # listings.location of these rows; the templates show an "email alert" pill for it
KEEP_DAYS = float(os.environ.get("DS_EMAIL_DAYS", "5"))   # nobody can re-check these sites, so old finds drop out
MAX_BYTES = 2 * 1024 * 1024
MAX_CARDS = 60
RESOLVE_BUDGET = 12             # seconds per email spent following click-tracking links


def _site(platform, domains, rx, url, search):
    return {"platform": platform, "domains": domains, "rx": re.compile(rx, re.I), "url": url, "search": search}


# rx runs on "host/path" of a link and captures the listing id; url rebuilds a clean link from it.
SITES = {
    "vestiaire": _site("Vestiaire", ("vestiairecollective.com",), r"vestiairecollective\.com(/[^?#]*?-(\d{5,})\.shtml)",
                       "https://www.vestiairecollective.com{0}", "https://www.vestiairecollective.com/search/?q="),
    "therealreal": _site("The RealReal", ("therealreal.com",), r"therealreal\.com(/products/(?:[^/?#]+/)*([^/?#]+))",
                         "https://www.therealreal.com{0}", "https://www.therealreal.com/products?keywords="),
    "mercari": _site("Mercari", ("mercari.com",), r"mercari\.com(/(?:us/)?item/(m\d+))",
                     "https://www.mercari.com/us/item/{1}/", "https://www.mercari.com/search/?keyword="),
    "ebay": _site("eBay", ("ebay.com",), r"ebay\.com(/itm/(?:[^/?#]+/)?(\d{9,}))",
                  "https://www.ebay.com/itm/{1}", "https://www.ebay.com/sch/i.html?_nkw="),
    "depop": _site("Depop", ("depop.com",), r"depop\.com(/products/([^/?#]+))",
                   "https://www.depop.com/products/{1}/", "https://www.depop.com/search/?q="),
    "vinted": _site("Vinted", ("vinted.com", "vinted.co.uk", "vinted.fr", "vinted.de", "vinted.it", "vinted.es", "vinted.nl"),
                    r"(vinted\.[a-z.]+/items/(\d+))[^/?#]*", "https://www.{0}", "https://www.vinted.com/catalog?search_text="),
    "poshmark": _site("Poshmark", ("poshmark.com",), r"poshmark\.com(/listing/(?:[^/?#]*-)?([0-9a-f]{24}))",
                      "https://poshmark.com/listing/{1}", "https://poshmark.com/search?query="),
    "grailed": _site("Grailed", ("grailed.com",), r"grailed\.com(/listings/(\d+))",
                     "https://www.grailed.com/listings/{1}", "https://www.grailed.com/shop?query="),
    "fashionphile": _site("Fashionphile", ("fashionphile.com",), r"fashionphile\.com(/(?:products|p)/([^/?#]+))",
                          "https://www.fashionphile.com{0}", "https://www.fashionphile.com/shop?search="),
}
SENDERS = [d for s in SITES.values() for d in s["domains"]]
SLUG_SITES = ("vestiaire", "therealreal", "depop", "fashionphile")   # the link itself spells out the item

# Mail from these sites that is not about new listings: never sent by the script, never read here.
SKIP_WORDS = ("order", "receipt", "invoice", "shipped", "delivered", "delivery", "refund", "return", "payment", "payout",
              "password", "verify", "verification", "code", "security", "login", "privacy", "agreement", "terms", "message")
_SKIP = re.compile(r"\b(" + "|".join(SKIP_WORDS) + r")s?\b", re.I)


# ---------------------------------------------------------------- links
def _host_in(host, domains):
    host = (host or "").lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in domains)


def site_of_sender(sender):
    addr = email.utils.parseaddr(sender or "")[1].lower()
    host = addr.rpartition("@")[2]
    return next((k for k, s in SITES.items() if _host_in(host, s["domains"])), None)


def listing_link(site, url):
    """(listing id, clean public URL) when the link is a listing on that marketplace, else None."""
    s = SITES[site]
    try:
        p = urllib.parse.urlsplit(url or "")
        if p.scheme not in ("http", "https") or not _host_in(p.hostname, s["domains"]):
            return None
    except ValueError:
        return None
    m = s["rx"].search(p.hostname.lower() + p.path)
    if not m:
        return None
    return f"{site if site != 'therealreal' else 'trr'}-{m.group(2)}"[:120], s["url"].format(*m.groups())


def _embedded(site, url):
    """A listing link carried openly inside a tracking link's query (?url=https%3A%2F%2F...)."""
    try:
        q = urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)
    except ValueError:
        return None
    for _, v in q:
        for x in (v, urllib.parse.unquote(v)):
            hit = listing_link(site, x) if x.startswith("http") else None
            if hit:
                return hit
    return None


def resolve(site, url, deadline, open_=None):
    """Follow a click-tracking link's redirects until they name a listing. Honours robots.txt, only public hosts, and stops
    before requesting anything on the marketplace itself. None when it can't tell."""
    for _ in range(4):
        hit = listing_link(site, url) or _embedded(site, url)
        if hit:
            return hit
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
        if host.removeprefix("www.") in SITES[site]["domains"] or time.time() >= deadline:
            return None
        try:
            require_public_url(url)
            if not robots_ok(url):
                return None
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            try:
                with (open_ or _open)(req, timeout=5) as r:
                    loc = r.headers.get("Location") if r.status in _REDIRECTS else None
            except urllib.error.HTTPError as e:
                loc = e.headers.get("Location") if e.code in _REDIRECTS else None
            if not loc:
                return None
            url = urllib.parse.urljoin(url, loc)
        except Exception:     # refused, private address, timeout, malformed: the listing just gets a search link
            return None
    return None


_IMG_PARAMS = {"w", "h", "width", "height", "q", "quality", "fit", "auto", "fm", "format", "dpr", "crop"}
_IMG_EXT = re.compile(r"\.(?:jpe?g|png|webp|avif)$", re.I)


def clean_image(src):
    """Photo URL without tracking: sizing parameters stay, anything else goes; '' when only a tracked URL would work."""
    try:
        p = urllib.parse.urlsplit((src or "").strip())
        if p.scheme not in ("http", "https") or not p.hostname or p.username:
            return ""
        q = urllib.parse.parse_qsl(p.query)
    except ValueError:
        return ""
    keep = [(k, v) for k, v in q if k.lower() in _IMG_PARAMS and len(v) <= 12]
    if len(keep) != len(q) and not _IMG_EXT.search(p.path):
        return ""
    return urllib.parse.urlunsplit(("https", p.netloc, p.path, urllib.parse.urlencode(keep), ""))


# ---------------------------------------------------------------- prices
_CUR = {"$": "USD", "US$": "USD", "USD": "USD", "£": "GBP", "GBP": "GBP", "€": "EUR", "EUR": "EUR",
        "C$": "CAD", "CA$": "CAD", "CAD": "CAD"}
_NUM = r"(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d{1,2})?(?!\d)|\d[\d.,]*)"      # 1,234.50 / 1.234,50 / 1 234,50
_PRICE = re.compile(rf"(?<![\w$])(US\s?\$|CA?\s?\$|AU?\s?\$|\$|£|€|USD|GBP|EUR|CAD)\s?({_NUM})|(?<![\w.,])({_NUM})\s?(€|£|USD|GBP|EUR|CAD)(?!\w)")
# "Save $50", "Est. retail $900", "4 payments of $88": money, but not the asking price
_NOT_BEFORE = re.compile(r"(save|saving|coupon|credit|shipping|postage|over|above|spend|payments? of|retail|rrp|originally|was|"
                         r"compare(?:d)? (?:at|to)|up to|under|get|extra|down from|fees?|protection)\W*$", re.I)
_NOT_AFTER = re.compile(r"^\W*(off\b|or more|and up|credit|shipping|postage|/\s?mo|per month|a month|retail|coupon|in savings|bonus)", re.I)


def _amount(s):
    s = re.sub(r"[ \u00a0\u202f]", "", s).rstrip(".,")
    i = max(s.rfind("."), s.rfind(","))
    if i >= 0 and len(s) - i - 1 in (1, 2):
        whole, frac = re.sub(r"[.,]", "", s[:i]), s[i + 1:]
    else:
        whole, frac = re.sub(r"[.,]", "", s), "0"
    try:
        return float(f"{whole or 0}.{frac}")
    except ValueError:
        return 0.0


def prices(text, before=""):
    """[(amount, currency)] of the asking prices in one line; `before` is the line above (a lone 'Shipping' label)."""
    out = []
    for m in _PRICE.finditer(text):
        lead = text[:m.start()].strip()
        if _NOT_BEFORE.search(lead or (before if len(before) <= 24 else "")) or _NOT_AFTER.search(text[m.end():]):
            continue
        cur = _CUR.get(re.sub(r"\s", "", m.group(1) or m.group(4)).upper())
        amt = _amount(m.group(2) or m.group(3))
        if cur and 1 <= amt < 1e6:
            out.append((amt, cur))
    return out


# ---------------------------------------------------------------- reading the email
_BLOCKS = {"td", "th", "div", "p", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "tr", "tbody", "center", "body",
           "section", "article", "ul", "html", "br"}
_CTA = re.compile(r"^\W*(shop(?: now| all| the.*)?|view(?: item| details| all| listing| more)?|see (?:item|more|all|details)|buy(?: it)? now|"
                  r"add to (?:bag|cart)|make (?:an )?offer|new(?: in| arrivals?| listing| today)?|just (?:in|listed)|like|save|love it|details|"
                  r"free shipping|(?:or )?best offer|price drop|discover|authenticated|in stock|only \d+ left|sale|now|was|price)\W*$", re.I)
_SIZE = re.compile(r"^(?:size|sz|taille)\s*[:\-]?\s*(\S.{0,18})$", re.I)
_COND = re.compile(r"^(?:condition\s*:?\s*)?((?:very |never )?(?:good|worn|fair|excellent|pristine|new|like new|gently used)(?: condition| with tags?)?)$", re.I)
_COND_LABEL = [("never worn", "New"), ("with tag", "New with tags"), ("pristine", "Like new"), ("excellent", "Like new"),
               ("like new", "Like new"), ("very good", "Gently used"), ("gently", "Gently used"), ("new", "New"),
               ("good", "Used - good"), ("fair", "Used - fair"), ("worn", "Worn")]


def _block(node):
    p = node.parent
    while p is not None and p.name not in _BLOCKS:
        p = p.parent
    return p


def _lines(el):
    """Visible text of an element as [(line, block element, link)], inline tags joined ('$' + '419' -> '$419')."""
    out = []
    for n in el.descendants:
        if not isinstance(n, NavigableString) or type(n) is not NavigableString:
            continue
        t = str(n)
        if not t.strip() and not out:
            continue
        b, a = _block(n), n.find_parent("a")
        if out and out[-1][1] is b and not getattr(n.previous_element, "name", None) == "br":
            out[-1][0] += t
            out[-1][2] = out[-1][2] or a
        else:
            out.append([t, b, a])
    res = []
    for t, b, a in out:
        t = re.sub(r"[\s\u200b\u200c\u034f\u00ad\ufeff]+", " ", t).strip()
        if t:
            res.append((t, b, a))
    return res


def _tiny(img):
    for k in ("width", "height"):
        m = re.match(r"\s*(\d+)", str(img.get(k) or ""))
        if m and int(m.group(1)) <= 40:
            return True
    return False


def _photos(el):
    return [i for i in el.find_all("img", src=True) if not _tiny(i) and str(i["src"]).startswith("http")]


def _links(el):
    return [a for a in ([el] if el.name == "a" else []) + el.find_all("a", href=True) if str(a.get("href")).startswith("http")]


_CUT = re.compile(r"\s*(?:…|\.\.\.)\s*$")


def _tidy(lines):
    """Drop repeats and cut-off copies ('Rick Owens Geob...') of a line that is also there in full."""
    out = []
    for t in dict.fromkeys(lines):
        stem = _CUT.sub("", t).lower()
        dup = next((i for i, o in enumerate(out) if _CUT.sub("", o).lower().startswith(stem) or stem.startswith(_CUT.sub("", o).lower())), None)
        if dup is None:
            out.append(t)
        elif len(stem) > len(_CUT.sub("", out[dup])):
            out[dup] = t
    return out


def _slug_title(url):
    slug = urllib.parse.unquote(urllib.parse.urlsplit(url).path)
    slug = re.sub(r"\.shtml$", "", slug).rstrip("/").rsplit("/", 1)[-1]
    words = [w for w in re.split(r"[-_]+", slug) if w and not re.fullmatch(r"(?=.*\d)[0-9a-z]{5,}", w)]
    return " ".join(words)


def _useful(t):
    return len(t) >= 3 and re.search(r"[^\W\d_]{2}", t) and not _CTA.match(t) and not _SIZE.match(t) and not _COND.match(t)


def _read_card(site, els):
    """One listing out of the elements that belong to it: {title, prices, size, condition, image, links}, or None."""
    lines = [x for el in els for x in _lines(el)]
    links = [a for el in els for a in _links(el)]
    found, names, linked, size, cond, before = [], [], [], "", "", ""
    for t, _, a in lines:
        found += prices(t, before)
        before = t
        m = _SIZE.match(t)
        if m and not size:
            size = m.group(1).strip()
        m = _COND.match(t)
        if m and not cond:
            low = m.group(1).lower()
            cond = next(lab for w, lab in _COND_LABEL if w in low)
        rest = _PRICE.sub("", t).strip(" -–|·:,") if _PRICE.search(t) else t
        if not _useful(rest) or (rest != t and re.match(r"(save|was|now|retail|est|ship|or |down)", rest, re.I)):
            continue
        href = a.get("href") if a is not None else None
        if href and _host_in(urllib.parse.urlsplit(href).hostname, SITES[site]["domains"]) and not listing_link(site, href) \
                and (urllib.parse.urlsplit(href).hostname or "").removeprefix("www.") in SITES[site]["domains"]:
            continue             # a link to the seller's shop, a category ... not the item
        names.append(rest)
        if a is not None:
            linked.append(rest)
    alts = [re.sub(r"\s+", " ", i.get("alt") or "").strip() for el in els for i in _photos(el)]
    alts = [t for t in alts if _useful(t) and t.lower() not in ("alt", "image", "photo", "logo", "item", "product")]
    pick = _tidy(linked) or _tidy(names)
    title = " ".join(pick[:3])
    if linked and not taxonomy.find_brand(title):      # brand printed outside the link
        b = next((t for t in names if t not in linked and len(t) <= 40 and taxonomy.find_brand(t)), None)
        title = f"{b} {title}" if b else title
    if not title or any(_CUT.search(t) for t in pick[:3]):
        stem = _CUT.sub("", title).lower()
        title = next((t for t in alts if t.lower().startswith(stem) and len(t) > len(stem)), title)
    clean = next((h for h in (listing_link(site, a["href"]) or _embedded(site, a["href"]) for a in links) if h), None)
    if clean and site in SLUG_SITES and len(title.split()) < 3:
        slug = _slug_title(clean[1])
        title = slug if len(slug.split()) > len(title.split()) else title
    imgs = [u for u in (clean_image(i["src"]) for el in els for i in _photos(el)) if u]
    return {"title": title[:200].strip(), "prices": found, "size": size, "condition": cond or "Not specified",
            "image": imgs[0] if imgs else "", "links": links, "clean": clean}


def _keys(site, el):
    """Which listings an element is about: listing ids of its links, else its distinct photos (tracking links are opaque)."""
    ids = {h[0] for h in (listing_link(site, a["href"]) or _embedded(site, a["href"]) for a in _links(el)) if h}
    return ids or {i["src"] for i in _photos(el)}


def read_email(site, html):
    """(cards, listings seen without a price). Works on layout rather than on any one marketplace's template: a card is the
    smallest part of the email around a price that also has a name and a link, about a single listing."""
    soup = BeautifulSoup(html or "", "lxml")
    for t in soup(["style", "script", "head", "s", "del", "strike"]):
        t.decompose()
    for t in soup.find_all(style=re.compile(r"line-through", re.I)):
        t.decompose()
    cards, used = [], []
    # 1. links to one listing that together carry its name and price
    groups = {}
    for a in _links(soup):
        hit = listing_link(site, a["href"]) or _embedded(site, a["href"])
        groups.setdefault(hit[0] if hit else a["href"], []).append(a)
    for els in list(groups.values())[:400]:
        c = _read_card(site, els)
        if c["prices"] and c["title"] and (c["image"] or c["clean"]):
            cards.append(c)
            used += els
    done = {id(x) for x in used}
    # 2. price outside the links: grow the box around each price until it has a name and a link
    blocks, before = [], ""
    for t, b, _ in _lines(soup):
        if prices(t, before) and b is not None and not any(b is x for x in blocks):
            blocks.append(b)
        before = t
    boxes = []
    for b in blocks[:200]:
        cur, box = b, None
        while cur is not None and cur.name not in ("body", "html", "[document]"):
            if len(_keys(site, cur)) > 1 or any(id(x) in done for x in cur.find_all("a")) or id(cur.find_parent("a")) in done:
                break
            if _links(cur):
                box = cur
                if _photos(cur) and _read_card(site, [cur])["title"]:
                    break
            cur = cur.parent
        if box is not None:
            boxes.append(box)
    boxes.sort(key=lambda x: len(x.get_text()))
    kept = []
    for x in boxes:
        if any(k is x or x in k.parents for k in kept):     # a headline's box swallowing a card already read
            continue
        c = _read_card(site, [x])
        if c["prices"] and c["title"]:
            kept.append(x)
            cards.append(c)
    priced = {c["clean"][0] for c in cards if c["clean"]}
    seen = {k for k, els in groups.items() if listing_link(site, els[0]["href"]) or _embedded(site, els[0]["href"])}
    return cards[:MAX_CARDS], len(seen - priced)


def listings_from(site, html, received=None, resolver=resolve):
    """(listings in the shape every source uses, number seen without a price)."""
    s, out, ids = SITES[site], [], set()
    cards, unpriced = read_email(site, html)
    deadline = time.time() + RESOLVE_BUDGET
    for c in cards:
        amt, cur = min(c["prices"], key=lambda p: p[0])
        rate = 1.0 if cur == "USD" else sources.fx_usd(cur)
        price = round(amt * rate, 2)
        if price <= 0:
            continue
        hit = c["clean"]
        for a in [] if hit else sorted(c["links"], key=lambda a: a.find("img") is None)[:2]:
            hit = resolver(site, a["href"], deadline)
            if hit:
                break
        if not hit:       # never publish the tracking link: it is tied to the owner's account
            mark = hashlib.sha256(f"{c['title'].lower()}|{c['image']}".encode()).hexdigest()[:16]
            hit = f"{site}-mail-{mark}", s["search"] + urllib.parse.quote_plus(_CUT.sub("", c["title"])[:80])
        if hit[0] in ids:
            continue
        ids.add(hit[0])
        out.append({"platform": s["platform"], "id": hit[0], "title": c["title"], "price": price, "shipping": None,
                    "currency": "USD", "condition": c["condition"], "url": hit[1], "image": c["image"], "seller": "",
                    "location": LOCATION, "size": c["size"], "extra": "" if cur == "USD" else f"{cur} {amt:,.2f}",
                    "listed_at": datetime.datetime.fromtimestamp(received or time.time(), datetime.timezone.utc).isoformat(timespec="seconds"),
                    "comp": False})     # an alert is a hand-picked sample, not the market
    return out, unpriced


# ---------------------------------------------------------------- receiving and storing
def ingest(msg, now=None, resolver=resolve):
    """Store the listings of one email {id, from, subject, date (s), html}. Returns a small status dict."""
    now = now or time.time()
    site = site_of_sender(msg.get("from"))
    if not site:
        return {"status": "ignored", "why": "not from a supported marketplace"}
    subject = str(msg.get("subject") or "")[:200]
    if _SKIP.search(subject):
        return {"status": "ignored", "why": "not a listing alert"}
    html = str(msg.get("html") or "")
    mid = hashlib.sha256(str(msg.get("id") or f"{subject}|{html}").encode()).hexdigest()[:32]
    with db.conn() as c:
        if c.execute("SELECT 1 AS x FROM email_log WHERE id=?", (mid,)).fetchone():
            return {"status": "duplicate"}
    try:
        at = min(float(msg.get("date") or now), now)
    except (TypeError, ValueError):
        at = now
    items, unpriced = listings_from(site, html, at, resolver)
    with db.conn() as c:
        for l in items:
            c.execute("""INSERT INTO email_items(id, platform, data, received_at) VALUES(?,?,?,?)
                         ON CONFLICT(id) DO UPDATE SET data=excluded.data, received_at=excluded.received_at
                         WHERE excluded.received_at >= email_items.received_at""", (l["id"], l["platform"], json.dumps(l), at))
        c.execute("INSERT INTO email_log(id, platform, subject, received_at, found, unpriced) VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
                  (mid, SITES[site]["platform"], subject, at, len(items), unpriced))
        c.execute("DELETE FROM email_items WHERE received_at < ?", (now - 30 * 86400,))
        c.execute("DELETE FROM email_log WHERE received_at < ?", (now - 60 * 86400,))
    return {"status": "ok", "platform": SITES[site]["platform"], "listings": len(items), "without_price": unpriced}


def parse_eml(raw):
    """A saved .eml file as the message dict ingest() takes."""
    m = email.message_from_bytes(raw, policy=email.policy.default)
    body = m.get_body(preferencelist=("html",))
    try:
        date = email.utils.parsedate_to_datetime(str(m["Date"])).timestamp()
    except (TypeError, ValueError):
        date = None
    return {"id": str(m["Message-ID"] or ""), "from": str(m["From"] or ""), "subject": str(m["Subject"] or ""), "date": date,
            "html": body.get_content() if body is not None else ""}


def recent_items(now=None, days=KEEP_DAYS):
    since = (now or time.time()) - days * 86400
    with db.conn() as c:
        rows = c.execute("SELECT data FROM email_items WHERE received_at>=? ORDER BY received_at DESC", (since,)).fetchall()
    return [json.loads(r["data"]) for r in rows]


def recent_log(limit=30):
    with db.conn() as c:
        return c.execute("SELECT * FROM email_log ORDER BY received_at DESC LIMIT ?", (limit,)).fetchall()


def brand_rx(watch):
    """Compiled regex naming the watch's brand (its sources' brand filter, else its brand page / name), or None."""
    from . import search
    src = watch.get("sources") or {}
    pats = {p["brand"] for k, p in src.items() if isinstance(p, dict) and p.get("brand") and k != "poshmark"}
    if not pats:
        names = [str((src.get("poshmark") or {}).get("brand") or "").replace("_", " ")]
        names += [p.split("/")[0].replace("-", " ") for p in (src.get("grailed") or {}).get("paths") or [] if not p.startswith("categories/")]
        names.append(taxonomy.find_brand(watch.get("name") or "") or "")
        name = next((n for n in names if n.strip()), None)
        pats = {search.brand_regex(taxonomy.resolve_brand(name))} if name else set()
    try:
        return re.compile("|".join(sorted(p for p in pats if p)), re.I) if any(pats) else None
    except re.error:
        return None


def matches(item, watch, rx):
    """The alert email covers everything the owner follows there, so a watch only takes its own brand and item."""
    if rx is None and not (watch.get("must_include") or "").strip():
        return False
    return (rx is None or bool(rx.search(item["title"]))) and filters.matches_terms(item["title"], watch.get("must_include"))


def for_watch(watch, now=None):
    items = recent_items(now)
    if not items:
        return []
    rx = brand_rx(watch)
    return [l for l in items if matches(l, watch, rx)]


def overview(now=None):
    """Recent listings with the names of the watches that score them (for the admin page)."""
    ws = [(w, brand_rx(w)) for w in db.get_watches(enabled_only=True)]
    return [{**l, "watches": [w for w, rx in ws if matches(l, w, rx)]} for l in recent_items(now)]


# ---------------------------------------------------------------- the key and the Gmail script
def new_key():
    """Make a new ingest key (replaces the old one). Only its hash is stored, so it can be shown just once."""
    key = secrets.token_urlsafe(32)
    db.set_setting("email_key_hash", hashlib.sha256(key.encode()).hexdigest())
    return key


def has_key():
    return bool(db.get_setting("email_key_hash"))


def key_ok(key):
    want = db.get_setting("email_key_hash")
    return bool(want and key) and secrets.compare_digest(hashlib.sha256(str(key).encode()).hexdigest(), want)


_SCRIPT = """// Dealsnipe: sends your marketplace alert emails to your Dealsnipe app.
// It reads only mail that matches QUERY below, and changes nothing in your mailbox.
// Paste into a new project at script.google.com, choose "setup" in the toolbar, press Run, and approve.
// To stop: delete this project.
const APP = __APP__;
const KEY = __KEY__;
const SENDERS = __SENDERS__;
const QUERY = 'from:(' + SENDERS.join(' OR ') + ') newer_than:3d -subject:(__SKIP__)';

function setup() {
  ScriptApp.getProjectTriggers().forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('checkAlerts').timeBased().everyMinutes(15).create();
  checkAlerts();
}

function checkAlerts() {
  const store = PropertiesService.getScriptProperties();
  const done = JSON.parse(store.getProperty('done') || '[]');
  const oldest = Date.now() - 4 * 86400000;
  let sent = 0;
  for (const thread of GmailApp.search(QUERY, 0, 50)) {
    for (const m of thread.getMessages()) {
      const id = m.getId();
      const from = (m.getFrom().match(/<([^>]+)>/) || [null, m.getFrom()])[1].toLowerCase();
      const host = from.split('@').pop();
      const known = SENDERS.some(d => host === d || host.endsWith('.' + d));
      if (!known || done.includes(id) || m.getDate().getTime() < oldest) continue;
      if (sent >= 20) return;   // the rest go in the next run
      const r = UrlFetchApp.fetch(APP, {
        method: 'post', contentType: 'application/json', muteHttpExceptions: true,
        headers: { Authorization: 'Bearer ' + KEY },
        payload: JSON.stringify({ id: id, from: from, subject: m.getSubject(), date: m.getDate().getTime() / 1000, html: m.getBody() })
      });
      const code = r.getResponseCode();
      if (code === 401) throw new Error('Dealsnipe did not accept this key. Create a new script on its Email alerts page.');
      if (code !== 200 && code !== 413) return;   // app asleep or busy: try again next run
      done.push(id);
      store.setProperty('done', JSON.stringify(done.slice(-350)));
      sent++;
    }
  }
}
"""


def build_script(endpoint, key):
    return (_SCRIPT.replace("__APP__", json.dumps(endpoint)).replace("__KEY__", json.dumps(key))
            .replace("__SENDERS__", json.dumps(SENDERS)).replace("__SKIP__", " OR ".join(SKIP_WORDS)))
