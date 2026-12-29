"""Deal Sniper web app: public, read-mostly, rate-limited by IP hash."""
import hashlib, json, os, re, secrets, threading, time
from functools import wraps
from urllib.parse import urlencode

from flask import (Flask, Response, abort, flash, jsonify, redirect, render_template, request, session, url_for)

from dealsniper import memory
memory.limit_arenas()   # before any worker/scan threads exist: 2 malloc arenas, not 8 x CPUs

from dealsniper import alerts, appraise, auctions, authenticity, availability, db, ebay_notify, email_alerts, facets, query, scan, scoring, search, seeds, shipping, sorting, suggest, tagger, taxonomy, translate, vision
from dealsniper.sources import FASHION_SOURCES, LABELS, REGION, SHOPIFY_SHOPS, STATUS, ebay_enabled, scanned_stores

_PROD = bool(os.environ.get("RENDER") or os.environ.get("DATABASE_URL", "").strip())
if _PROD and not (os.environ.get("DS_SECRET_KEY") and os.environ.get("DS_IP_SALT")):
    raise RuntimeError("DS_SECRET_KEY and DS_IP_SALT must be set when running on Render or with DATABASE_URL")

app = Flask(__name__)
app.secret_key = os.environ.get("DS_SECRET_KEY") or secrets.token_hex(16)
app.config["MAX_CONTENT_LENGTH"] = 7 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = _PROD
ADMIN_PW = os.environ.get("DS_ADMIN_PASSWORD", "")
SALT = os.environ.get("DS_IP_SALT") or app.secret_key
MAX_WATCHES = int(os.environ.get("DS_MAX_WATCHES", "40"))
LIMITS = {"scan": (4, 3600), "search": (20, 3600), "live_search": (12, 3600), "watch": (3, 86400),
          "ref": (12, 86400), "login": (8, 3600), "appraise": (60, 3600)}
# Shared anonymous budget so many client IPs cannot stack CLIP work on the 512 MB box.
GLOBAL_LIMITS = {"scan": (16, 3600), "live_search": (24, 3600)}
BOOT = time.time()
db.init()
seeds.seed(db)
_running = set()
SCAN_LOCK = threading.Lock()  # one scan at a time (CPU/RAM on the free tier)
_CSRF_EXEMPT = {"/ebay/account-deletion", "/email-alerts/ingest", "/api/appraise"}   # own key / signature; appraise: called by the browser extension, changes nothing
_SAFE_NEXT = re.compile(r"^/[^/\\]")
COOKIE_SECURE = app.config["SESSION_COOKIE_SECURE"]
CSP = ("default-src 'self'; img-src 'self' data: https: http:; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; "
       "base-uri 'self'; object-src 'none'")


def client_ip():
    """Visitor IP for rate limits. Cloudflare's connecting IP is trusted; raw X-Forwarded-For is not."""
    cf = (request.headers.get("CF-Connecting-IP") or "").strip()
    if cf:
        return cf.split(",")[0].strip()
    return (request.remote_addr or "").strip()


def ip_hash():
    return hashlib.sha256((SALT + client_ip()).encode()).hexdigest()[:24]


def limited(kind):
    if is_admin():
        return False
    n, win = LIMITS[kind]
    return not db.rate_ok(ip_hash(), kind, n, win)


def global_limited(kind):
    """Anonymous live-search and scan budget shared by every visitor. Admin is exempt."""
    if is_admin():
        return False
    n, win = GLOBAL_LIMITS[kind]
    return not db.rate_ok("global", "g_" + kind, n, win)


def owns_watch(w):
    """Admin, or the visitor whose created_by hash matches this watch."""
    if is_admin():
        return True
    owner = (w or {}).get("created_by") or ""
    mine = ip_hash()
    return bool(owner) and len(owner) == len(mine) and secrets.compare_digest(owner, mine)


def safe_next(nxt, fallback=None):
    """Same-origin relative path only. Rejects //, backslashes, and absolute URLs."""
    fallback = fallback or url_for("index")
    nxt = (nxt or "").strip()
    if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt or "://" in nxt or "\n" in nxt or "\r" in nxt:
        return fallback
    if not _SAFE_NEXT.match(nxt) and nxt != "/":
        return fallback
    return nxt


def csrf_token():
    tok = session.get("_csrf")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["_csrf"] = tok
    return tok


def _csrf_ok():
    sent = (request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or "").strip()
    expect = session.get("_csrf") or ""
    return bool(sent and expect and secrets.compare_digest(sent, expect))


def safe_http_url(u):
    """Listing href/src: only http(s) URLs are emitted."""
    if not isinstance(u, str):
        return ""
    u = u.strip()
    if u.lower().startswith(("http://", "https://")) and "\\" not in u and "\n" not in u and "\r" not in u:
        return u
    return ""


@app.before_request
def _csrf_protect():
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return None
    if request.path in _CSRF_EXEMPT:
        return None
    csrf_token()
    if not _csrf_ok():
        abort(400)
    return None


@app.after_request
def _security_headers(resp):
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    resp.headers["Content-Security-Policy"] = CSP
    proto = (request.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
    cfv = request.headers.get("CF-Visitor") or ""
    if request.is_secure or proto == "https" or '"https"' in cfv:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return resp


def is_admin():
    return bool(ADMIN_PW) and session.get("admin")


def admin(f):
    @wraps(f)
    def w(*a, **k):
        if not is_admin():
            if not ADMIN_PW:
                abort(403)
            return redirect(url_for("login", next=request.path))
        return f(*a, **k)
    return w


VIEWS = ("gallery", "table")
IMG_SIZES = ("standard", "large", "xl")
DEFAULT_VIEW, DEFAULT_IMG = "gallery", "large"
DISPLAY_MAX_AGE = 365 * 86400
FACET_KEYS = ("gender", "size", "strict", "unk", "q", "min_price", "max_price", "auction", "platform")
PAGE_LINKS = (("index", "Deal feed"), ("ending_soon", "Ending soon"), ("visual_search", "Search"), ("watches", "Watches"),
              ("engine", "Engine"), ("new_watch", "+ Watch"), ("sources", "Sources"))


def display_prefs():
    """(view, img_size): ?view= / ?img= override > ds_view / ds_img_size cookies > defaults. Public, no login."""
    v = request.args.get("view") or request.cookies.get("ds_view")
    i = request.args.get("img") or request.cookies.get("ds_img_size")
    return (v if v in VIEWS else DEFAULT_VIEW), (i if i in IMG_SIZES else DEFAULT_IMG)


def translate_pref():
    """Auto-translate JP/KR titles to English: ?tr=0|1 override > ds_translate cookie > ON by default. Public, no login."""
    v = str(request.args.get("tr") or request.cookies.get("ds_translate") or "1").strip().lower()
    return v not in ("0", "off", "false", "no")


def country_pref():
    """Delivery country for shipping estimates and the flip math: ?country= override > ds_country cookie > US."""
    return shipping.norm_country(request.args.get("country") or request.cookies.get("ds_country"))


@app.template_filter("shipnote")
def shipnote(q):
    return shipping.breakdown(q)


@app.template_filter("dtitle")
def dtitle(r):
    """Listing title to show: the English translation when auto-translate is on (and one exists), else the original."""
    return translate.display_title(r, translate_pref())


@app.template_filter("translated")
def translated(r):
    return translate_pref() and translate.is_translated(r)


@app.template_filter("httpurl")
def httpurl(u):
    return safe_http_url(u)


_SHOPIFY_CDN = ["ec.2ndstreetusa.com/cdn/shop/"] + [s["base"].split("//")[1] + "/cdn/shop/" for s in SHOPIFY_SHOPS.values()]


@app.template_filter("hires")
def hires(u):
    """Bigger variant of a listing photo for the gallery, only for CDNs where the larger size is verified to exist.
    (Stored URLs are untouched: CLIP embeddings are keyed on them.)"""
    if not u or not isinstance(u, str):
        return u
    if "img.fril.jp/img/" in u:
        return re.sub(r"(img\.fril\.jp/img/\d+/)m/", r"\1l/", u)
    if "media.bunjang.co.kr/" in u:
        return u.replace("_w360.", "_w840.")
    if "www.trefac.jp/image/item/" in u:
        return u.replace("/w400/", "/w480/")
    if any(h in u for h in _SHOPIFY_CDN):
        return u.replace("width=400", "width=800")
    if "auc-pctr.c.yimg.jp/" in u:
        return u.replace("w=300&h=300", "w=800&h=800")
    return u


def store_groups():
    """[(group, [(platform, label)])] for the store filter: every scanned store, listed even before it has a deal, then
    the ones that only arrive through alert emails."""
    scanned = scanned_stores()
    known = {p.lower() for p, _ in scanned}
    mail = sorted({s["platform"] for s in email_alerts.SITES.values() if s["platform"].lower() not in known})
    return [("Scanned stores", sorted(scanned, key=lambda x: x[1].lower())), ("From your alert emails", [(p, p) for p in mail])]


@app.context_processor
def ctx():
    def sort_header(key, label=None):
        return sorting.header(key, *sorting.parse(request.args), request.path, request.args, label)
    def href(**over):
        """Current page + current query args, with some overridden (value None/'' drops the arg)."""
        params = [(k, v) for k, v in request.args.items(multi=True) if k not in over]
        params += [(k, v) for k, v in over.items() if v not in (None, "")]
        return request.path + ("?" + urlencode(params) if params else "")

    def keep_args():
        """Hidden-input pairs: every current arg except the gender/size facets (the form re-supplies those)."""
        return [(k, v) for k, v in request.args.items(multi=True) if k not in FACET_KEYS]

    def chips():
        """Removable active-filter chips for the current page: [{label, href}] (each href drops just that filter)."""
        fc = facets.parse_args(request.args)
        out = []
        niche = request.args.get("niche")
        if request.endpoint == "index" and niche:
            out.append({"label": f"Category: {niche}", "href": href(niche=None)})
        if fc["platform"]:
            out.append({"label": f"Marketplace: {fc['platform']}", "href": href(platform=None)})
        if fc["gender"]:
            out.append({"label": facets.GENDER_LABELS[fc["gender"]] + (" (stated only)" if fc["strict"] else ""),
                        "href": href(gender=None, strict=None)})
        if fc["size"]:
            out.append({"label": f"Size: {fc['size']}" + (" (+ no size)" if fc["unk"] else ""), "href": href(size=None, unk=None)})
        if fc["min_price"] is not None or fc["max_price"] is not None:
            out.append({"label": facets.price_label(fc["min_price"], fc["max_price"]), "href": href(min_price=None, max_price=None)})
        if fc["q"]:
            out.append({"label": f"“{fc['q']}”", "href": href(q=None)})
        if fc["auction"]:
            out.append({"label": "Live auctions only", "href": href(auction=None)})
        return out

    def clear_all_href():
        return href(niche=None, **{k: None for k in FACET_KEYS})
    ds_view, ds_img = display_prefs()
    return {"store_groups": store_groups(), "chips": chips, "clear_all_href": clear_all_href, "page_links": PAGE_LINKS, "endpoint": request.endpoint, "ds_view": ds_view, "ds_img": ds_img, "ds_tr": translate_pref(), "ds_country": country_pref(),
            "ds_country_name": shipping.COUNTRIES[country_pref()][0], "is_admin": is_admin(), "clip": vision.clip_available(), "sort_header": sort_header,
            "sort_columns": sorting.COLUMNS, "src_labels": LABELS, "region": REGION, "href": href,
            "keep_args": keep_args, "gone_labels": availability.LABELS, "sort_defaults": {k: d for k, (_, d) in sorting.SEARCH_COLUMNS.items()}, "fc": facets.parse_args(request.args), "gender_labels": facets.GENDER_LABELS,
            "size_suggestions": facets.SIZE_SUGGESTIONS, "size_js": facets.js_config(), "query_js": query.js_config(), "sorted_by": sorting.parse(request.args)[0], "csrf_token": csrf_token()}


@app.template_filter("ldata")
def ldata(r):
    """JSON for a listing's data-l attribute (what the Saved list and the photo zoom read)."""
    p = r.get("price")
    d = {"url": safe_http_url(r.get("url")), "title": r.get("title") or "", "price": p if isinstance(p, (int, float)) else None,
         "image": safe_http_url(hires(r.get("image"))), "platform": r.get("platform") or "",
         "size": r.get("size") or "", "gender": r.get("gender") or ""}
    if r.get("size_eq"):
        d["size_eq"] = r["size_eq"]   # converted size ('≈ US 9 · EU 42'), shown on the Saved page like everywhere else
    if shipping.origin_of(r) in shipping.SELLER_SHIPS and isinstance(r.get("shipping"), (int, float)):
        d["ship"] = r["shipping"]   # eBay UK/EU seller's stated US shipping: Saved re-quotes landed cost with it
    a = r.get("auction")
    if isinstance(a, dict) and a.get("ends_at"):   # Saved shows time left + the bid behind the estimated price
        d["auc"] = {k: a.get(k) for k in ("ends_at", "bid", "bids", "low", "high", "buy_now")}
    if r.get("location") == email_alerts.LOCATION:
        d["via"] = "email"
    if translate.is_translated(r):
        d["en"] = r["title_en"]   # Saved + zoom show this when auto-translate is on, the original title otherwise
    m = r.get("math") if isinstance(r.get("math"), dict) else {}
    if m.get("market") and isinstance(m.get("net_profit"), (int, float)):
        d["profit"] = m["net_profit"]   # expected flip profit when saved (Saved shows it like the feed cards)
    if r.get("watch_id") and r.get("id") and not r.get("live"):
        d["deal"] = url_for("deal", wid=r["watch_id"], lid=r["id"])   # the listing's own deal page
    return json.dumps(d, ensure_ascii=False, separators=(",", ":"))


@app.template_filter("landed")
def landed(r):
    """What the item really costs delivered: the flip math's total buy cost when scored (price + shipping in + import),
    else price + the shipping estimate. None when there is no price."""
    p = r.get("price")
    if not isinstance(p, (int, float)):
        return None
    m = r.get("math") or {}
    if m.get("market") and m.get("cost"):
        return m["cost"]
    q = r.get("ship") if isinstance(r.get("ship"), dict) else None
    return round(p + float(q.get("total") or 0), 2) if q else p


def best_today(deals, n=8, now=None):
    """'Best deals today': the strongest profitable finds first seen in the last 24 h (or, on a quiet day, right now).
    Returns (rows, label)."""
    now = now or time.time()
    good = [d for d in deals if (d.get("math") or {}).get("net_profit") and d["math"]["net_profit"] > 0 and (d.get("score") or 0) > 0]
    good.sort(key=lambda d: -(d.get("score") or 0))
    fresh = [d for d in good if (d.get("first_seen") or 0) >= now - 86400]
    if len(fresh) >= 3:
        return fresh[:n], "Best deals today"
    return good[:n], "Best deals right now"


@app.template_filter("endtime")
def endtime(ts):
    """Auction end time in Japan time (where Yahoo! Auctions runs): 'Sat 13 Dec, 21:53 JST'."""
    import datetime
    try:
        t = datetime.datetime.fromtimestamp(float(ts), datetime.timezone(datetime.timedelta(hours=9)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    return t.strftime("%a %d %b, %H:%M JST")


@app.template_filter("num")
def num_filter(v):
    return facets.num(v)


@app.template_filter("money")
def money(v):
    return "—" if v is None else f"${v:,.0f}"


@app.template_filter("glabel")
def glabel(g):
    return {"mens": "Men's", "womens": "Women's", "unisex": "Unisex"}.get(g, "")


@app.template_filter("pct")
def pct(v):
    return "—" if v is None else f"{v*100:.0f}%"


@app.template_filter("ago")
def ago(ts):
    if not ts:
        return "never"
    s = int(time.time() - ts)
    return f"{s}s ago" if s < 90 else f"{s//60}m ago" if s < 5400 else f"{s//3600}h ago"


@app.template_filter("vclass")
def vclass(v):
    return {authenticity.VERIFIED: "good", authenticity.REVIEW: "warn", authenticity.QUARANTINE: "bad"}.get(v, "mut")


def run_scan(w):
    with SCAN_LOCK:
        try:
            return scan.run_watch(w)
        finally:
            scan.STAGE["s"] = "idle"
            memory.trim()


def start_scan(w):
    if w["id"] in _running:
        return False
    _running.add(w["id"])

    def job():
        try:
            run_scan(db.get_watch(w["id"]) or w)
        except Exception as e:
            app.logger.warning("scan failed: %s", e)
        finally:
            _running.discard(w["id"])
    threading.Thread(target=job, daemon=True).start()
    return True


# ------------------------------------------------------------------ pages
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if limited("login"):
            flash("Too many login attempts. Try again later.")
            return render_template("login.html")
        pw = request.form.get("pw", "")
        if ADMIN_PW and isinstance(pw, str) and secrets.compare_digest(pw, ADMIN_PW):
            session["admin"] = True
            return redirect(safe_next(request.args.get("next")))
        flash("Wrong password")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.pop("admin", None)
    return redirect(url_for("index"))


@app.route("/")
def index():
    niche = request.args.get("niche")
    fc = facets.parse_args(request.args)
    deals = scan.search_deals(fc) if fc["q"] else scan.top_deals(None, limit=400 if facets.active(fc) else 150, platform=fc["platform"])
    watches = {w["id"]: w for w in db.get_watches()}
    if niche:
        deals = [d for d in deals if d.get("niche") == niche]
    deals = facets.apply(deals, fc)
    if not fc["q"]:
        deals = deals[:150]
    shipping.localize(deals, country_pref(), watches)   # landed cost + flip math for the visitor's country
    if fc["q"]:
        deals = sorting.cheapest_match(deals)[:150]
    sort, sdir = sorting.parse(request.args)
    deals = sorting.sort_rows(deals, sort, sdir)
    for d in deals:
        d["is_alert"] = bool(d["math"].get("market")) and scoring.is_alert(d["math"], watches.get(d["watch_id"], {}))
    with db.conn() as c:
        q = c.execute("SELECT COUNT(*) AS n FROM listings WHERE verdict=?", (authenticity.QUARANTINE,)).fetchone()["n"]
        nf = c.execute("SELECT COUNT(*) AS n FROM listings WHERE verdict=?", (authenticity.NOISE,)).fetchone()["n"]
    best, best_label = ([], "") if (chips_active(fc) or request.args.get("sort")) else best_today(deals)
    return render_template("index.html", deals=deals, best=best, best_label=best_label, watches=list(watches.values()), niche=niche, sort=sort, sdir=sdir,
                           count=len(deals), qfix=facets.corrected(fc),
                           running=_running, nq=q, nf=nf)


def chips_active(fc):
    return facets.active(fc) or bool(request.args.get("niche"))


@app.route("/watches")
def watches():
    """Every watch, with its last scan and how many leads it has right now."""
    ws = db.get_watches()
    with db.conn() as c:
        counts = {r["watch_id"]: r["n"] for r in c.execute(
            "SELECT l.watch_id, COUNT(*) AS n FROM listings l JOIN watches w ON w.id=l.watch_id "
            f"WHERE l.ok=1 AND l.score>0 AND {availability.live_sql('l.')} AND l.last_seen >= w.last_scan - 3600 GROUP BY l.watch_id").fetchall()}
    return render_template("watches.html", ws=ws, counts=counts, running=_running)


@app.route("/deal/<int:wid>/<path:lid>")
def deal(wid, lid):
    """One listing on one page: photo, price + landed cost, flip math, authenticity signals and shipping."""
    w = db.get_watch(wid) or abort(404)
    with db.conn() as c:
        r = c.execute("SELECT l.*, w.name AS watch, w.niche AS niche FROM listings l JOIN watches w ON w.id=l.watch_id "
                      "WHERE l.watch_id=? AND l.id=?", (wid, lid)).fetchone() or abort(404)
    if not r["gone"]:
        availability.want(r["url"])     # someone is looking at it: re-check it now
    scan.load_rows([r])
    shipping.localize([r], country_pref(), {wid: w})
    m = r.get("math") or {}
    r["is_alert"] = not r["gone"] and bool(m.get("market")) and scoring.is_alert(m, w)
    return render_template("deal.html", r=r, m=m, w=w, q=r.get("ship"), fee_label=scoring.FEES.get(m.get("sell_on") or "", {}).get("label"))


@app.route("/ending-soon")
def ending_soon():
    """'Ending soon' view: the deal feed limited to live auctions (Yahoo! Auctions Japan), soonest first.
    Any other current filters are kept."""
    params = [(k, v) for k, v in request.args.items(multi=True) if k not in ("sort", "dir", "auction")]
    return redirect(url_for("index") + "?" + urlencode(params + [("auction", "1"), ("sort", "ends"), ("dir", "asc")]))


@app.route("/watch/<int:wid>")
def watch(wid):
    w = db.get_watch(wid) or abort(404)
    tab = "flagged" if request.args.get("tab") == "flagged" else "deals"
    with db.conn() as c:
        rows = c.execute(f"SELECT * FROM listings WHERE watch_id=? AND last_seen >= ? AND {availability.live_sql()} ORDER BY COALESCE(score,-1) DESC, COALESCE(auth_score,-1) DESC",
                         (wid, (w.get("last_scan") or 0) - 3600)).fetchall()
        base = scoring.baseline(scoring.comp_pool(db.comp_rows(c, wid), w), w.get("ask_to_sale"))
        refs = c.execute("SELECT id, source, image_url FROM refs WHERE watch_id=? ORDER BY id", (wid,)).fetchall()
    scan.load_rows(rows)   # math / reasons / auction JSON + auction time left
    fc = facets.parse_args(request.args)
    rows = facets.apply(rows, fc)   # gender / size / q / price / auctions only (both tabs)
    shipping.localize(rows, country_pref(), {wid: w})
    good = [r for r in rows if r["verdict"] in authenticity.COMP_OK]
    bad = [r for r in rows if r["verdict"] not in authenticity.COMP_OK]
    bad.sort(key=lambda r: (r["verdict"] != authenticity.QUARANTINE, r["auth_score"] or 0))
    if fc["q"]:
        good, bad = sorting.cheapest_match(good), sorting.cheapest_match(bad)
    sort, sdir = sorting.parse(request.args)
    good = sorting.sort_rows(good, sort, sdir)
    bad = sorting.sort_rows(bad, sort, sdir)
    w["status"] = json.loads(w.get("last_status") or "{}")
    return render_template("watch.html", w=w, rows=good if tab == "deals" else bad, tab=tab, count=len(good) if tab == "deals" else len(bad), base=base, sort=sort, sdir=sdir,
                           running=_running, qfix=facets.corrected(fc), refs=refs, n_good=len(good), n_bad=len(bad), can_mutate=owns_watch(w))


def _form_to_watch(f):
    def num(k):
        v = (f.get(k) or "").strip().replace("$", "").replace(",", "")
        try:
            return float(v) if v else None
        except ValueError:
            return None
    try:
        sources = json.loads(f.get("sources") or "{}")
        assert isinstance(sources, dict) and set(sources) <= set(FASHION_SOURCES)
    except Exception:
        sources = None
    return {"name": (f.get("name", "").strip() or "Untitled")[:80], "niche": f.get("niche"),
            "query": f.get("query", "").strip()[:80], "must_include": f.get("must_include", "").strip()[:200],
            "exclude": f.get("exclude", "").strip()[:300], "sources": sources,
            "resell_platform": f.get("resell_platform", "grailed") if f.get("resell_platform") in scoring.FEES else "grailed",
            "ship_out": num("ship_out") or 0, "default_ship_in": num("default_ship_in") or 0,
            "market_override": num("market_override"),
            "min_discount": (num("min_discount") or 25) / 100, "min_profit": num("min_profit") or 0,
            "min_confidence": (num("min_confidence") or 45) / 100, "max_price": num("max_price"),
            "retail": num("retail"), "ask_to_sale": (num("ask_to_sale") or 85) / 100,
            "sizes": f.get("sizes", "").strip()[:80], "product_url": f.get("product_url", "").strip()[:500],
            "import_ship": num("import_ship") or None,   # blank / 0 = auto (shipping predictor)
            "import_duty": (num("import_duty") if num("import_duty") is not None else 15) / 100,
            "interval_min": max(15, int(num("interval_min") or 30)), "enabled": 1 if f.get("enabled") else 0}


def _form_view(base, form, parsed):
    """Watch dict for re-rendering edit.html after a rejected POST: the typed text fields as typed, but the numeric ones
    (stored as fractions: min_discount, import_duty ... and read by the template as such) from the parsed form, never
    the raw '25' strings (that mismatch was the 500 on POST /watches/new)."""
    w = {**base, **form.to_dict()}
    w.update({k: parsed[k] for k in ("min_discount", "min_profit", "min_confidence", "max_price", "retail", "ask_to_sale",
                                     "ship_out", "import_ship", "import_duty", "interval_min", "enabled")})
    return w


def _sources_from_simple(f):
    """Public form: build sources from plain fields instead of JSON."""
    src = {}
    if f.get("grailed_paths"):
        src["grailed"] = {"paths": [p.strip().strip("/") for p in f["grailed_paths"].split(",") if p.strip()][:3]}
    if f.get("poshmark_brand"):
        src["poshmark"] = {"brand": f["poshmark_brand"].strip().replace(" ", "_")[:60], "query": f.get("query", "").strip()}
    if f.get("yahoojp_query"):
        src["yahoojp"] = {"query": f["yahoojp_query"].strip()}
    # v3 marketplaces ride along automatically: English brand + keywords for 2nd Street USA,
    # Bunjang Global and VSP, the Japanese keywords for Rakuma; all brand-filtered.
    brand = (f.get("poshmark_brand") or "").replace("_", " ").strip() or \
        (src.get("grailed", {}).get("paths") or [""])[0].split("/")[0].replace("-", " ")
    info = taxonomy.resolve_brand(brand) if brand else None
    brx = search.brand_regex(info) if info else ""
    en = " ".join(x for x in ((info or {}).get("brand") or brand, f.get("query", "").strip()) if x).strip()[:80]
    if en and brx:
        src["secondstreet"] = {"query": en, "brand": brx}
        src["bunjang"] = {"query": en}
        if info.get("known"):
            src["vsp"] = {"query": en, "brand": brx}
            jp = (src.get("yahoojp") or {}).get("query")
            if jp:
                src["trefac"] = {"query": jp, "brand": brx}
            for k, s in SHOPIFY_SHOPS.items():
                if s["lang"] == "en" or jp:
                    src[k] = {"query": jp if s["lang"] == "jp" else en, "brand": brx}
        if ebay_enabled():
            src["ebay"] = {"query": en, "brand": brx}
            src["ebay_intl"] = {"query": en, "brand": brx}
    if src.get("yahoojp"):
        src["rakuma"] = {"query": src["yahoojp"]["query"], **({"brand": brx} if brx else {})}
    return src


@app.route("/watches/new", methods=["GET", "POST"])
def new_watch():
    blank = {"sources": {}, "resell_platform": "grailed", "niche": "footwear", "import_ship": None, "import_duty": 0.15,
             "min_discount": 0.25, "min_profit": 50, "min_confidence": 0.45, "interval_min": 30, "enabled": 1,
             "ship_out": 15, "default_ship_in": 0}
    if request.method == "POST":
        if len(db.get_watches()) >= MAX_WATCHES and not is_admin():
            flash("This demo is at its watch limit. Try an existing watch or visual search.")
            return redirect(url_for("index"))
        if limited("watch"):
            flash("You've added 3 watches today. Please come back tomorrow.")
            return redirect(url_for("index"))
        d = _form_to_watch(request.form)
        d["sources"] = d["sources"] if is_admin() and request.form.get("sources") else _sources_from_simple(request.form)
        if not d["sources"]:
            flash("Add at least one source (a Grailed designer path, a Poshmark brand, or Yahoo JP keywords).")
            return render_template("edit.html", w=_form_view(blank, request.form, d), fees=scoring.FEES, new=True)
        d["created_by"] = ip_hash()
        wid = db.save_watch(d)
        if search.attach_search_ref(wid, request.form.get("ref_token")):
            flash("Your search photo was added as this watch's reference photo.")
        if d.get("product_url"):
            try:
                res = search.import_product(wid, d["product_url"])
                upd = {}
                if res["retail"] and not d.get("retail"):
                    upd["retail"] = res["retail"]
                if upd:
                    db.save_watch(upd, wid)
                flash(f"Imported {res['added']} reference photo(s)" + (f" and retail ${res['retail']:,.0f}" if res.get("retail") else ""))
            except search.SearchError as e:
                flash(f"Product link: {e}")
        if global_limited("scan"):
            flash("Watch saved. The free server is at its scan limit for this hour; the background poller will scan it shortly.")
        else:
            start_scan(db.get_watch(wid))
        return redirect(url_for("watch", wid=wid))
    pre = {k: request.args[k] for k in ("name", "niche", "query", "must_include", "retail", "product_url", "grailed_paths",
                                        "poshmark_brand", "yahoojp_query", "ref_token") if request.args.get(k)}
    return render_template("edit.html", w={**blank, **pre}, fees=scoring.FEES, new=True)


def _simple_from_sources(src):
    if isinstance(src, str):
        try:
            src = json.loads(src)
        except ValueError:
            src = {}
    src = src if isinstance(src, dict) else {}
    grailed = src.get("grailed") or {}
    return {"grailed_paths": ", ".join(grailed.get("paths") or []),
            "poshmark_brand": (src.get("poshmark") or {}).get("brand") or "",
            "yahoojp_query": (src.get("yahoojp") or {}).get("query") or ""}


@app.route("/watch/<int:wid>/edit", methods=["GET", "POST"])
def edit_watch(wid):
    w = db.get_watch(wid) or abort(404)
    if not owns_watch(w):
        abort(403)
    if request.method == "POST":
        d = _form_to_watch(request.form)
        if is_admin() and request.form.get("sources"):
            if d["sources"] is None:
                flash("Sources must be valid JSON with keys from: " + ", ".join(FASHION_SOURCES))
                return render_template("edit.html", w=_form_view(w, request.form, d), fees=scoring.FEES, new=False)
        else:
            built = _sources_from_simple(request.form)
            d["sources"] = built or w.get("sources") or {}
        db.save_watch(d, wid)
        return redirect(url_for("watch", wid=wid))
    view = w if is_admin() else {**w, **_simple_from_sources(w.get("sources"))}
    return render_template("edit.html", w=view, fees=scoring.FEES, new=False)


@app.post("/watch/<int:wid>/delete")
def delete(wid):
    w = db.get_watch(wid) or abort(404)
    if not owns_watch(w):
        abort(403)
    db.delete_watch(wid)
    return redirect(url_for("index"))


@app.post("/watch/<int:wid>/scan")
def scan_now(wid):
    w = db.get_watch(wid) or abort(404)
    if not owns_watch(w):
        abort(403)
    if w.get("last_scan") and time.time() - w["last_scan"] < 300 and not is_admin():
        flash("This watch was scanned in the last 5 minutes; results below are fresh.")
    elif limited("scan"):
        flash("Scan limit reached (4 per hour). The background poller keeps every watch fresh anyway.")
    elif global_limited("scan"):
        flash("The free server is at its scan limit for this hour. The background poller keeps every watch fresh anyway.")
    elif not start_scan(w):
        flash("Already scanning.")
    else:
        flash("Scan started. It takes 1–3 minutes (photos are analysed on a small free server); refresh shortly.")
    return redirect(url_for("watch", wid=wid))


@app.post("/watch/<int:wid>/refs")
def add_refs(wid):
    w = db.get_watch(wid) or abort(404)
    if not owns_watch(w):
        abort(403)
    if limited("ref"):
        flash("Reference limit reached for today.")
        return redirect(url_for("watch", wid=wid))
    try:
        if request.files.get("photo") and request.files["photo"].filename:
            search.add_ref(wid, "upload", data=request.files["photo"].read())
            flash("Reference photo added. It's used on the next scan.")
        elif request.form.get("image_url"):
            search.add_ref(wid, "image url", url=request.form["image_url"])
            flash("Reference photo added. It's used on the next scan.")
        elif request.form.get("product_url"):
            res = search.import_product(wid, request.form["product_url"])
            if res["retail"] and not db.get_watch(wid).get("retail"):
                db.save_watch({"retail": res["retail"]}, wid)
            flash(f"Imported {res['added']} official photo(s) from the product page"
                  + (f"; retail ${res['retail']:,.0f}" if res.get("retail") else "") + ".")
    except search.SearchError as e:
        flash(str(e))
    return redirect(url_for("watch", wid=wid))


@app.post("/ref/<int:rid>/delete")
def delete_ref(rid):
    with db.conn() as c:
        r = c.execute("SELECT watch_id FROM refs WHERE id=?", (rid,)).fetchone() or abort(404)
    w = db.get_watch(r["watch_id"]) or abort(404)
    if not owns_watch(w):
        abort(403)
    with db.conn() as c:
        c.execute("DELETE FROM refs WHERE id=?", (rid,))
    return redirect(url_for("watch", wid=r["watch_id"]))


@app.route("/ref/<int:rid>.jpg")
def ref_img(rid):
    with db.conn() as c:
        r = c.execute("SELECT thumb FROM refs WHERE id=?", (rid,)).fetchone()
    if not r or not r["thumb"]:
        abort(404)
    return Response(r["thumb"], mimetype="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


@app.route("/search", methods=["GET", "POST"])
def visual_search():
    v = {"results": None, "err": None, "qthumb": None, "mode": None, "plan": None, "info": None, "product": None,
         "prefill": None, "tags": None, "live": None, "n_indexed": 0}
    f = facets.parse_args(request.values)
    sort, sdir = sorting.parse_search(request.values)
    v["f"], v["sort"], v["sdir"] = f, sort, sdir
    v["facets_active"] = facets.active(f)
    if request.method == "POST":
        live = request.form.get("mode", "live") != "indexed"
        if limited("search") or (live and limited("live_search")):
            v["err"] = ("Live marketplace search is limited to 12 per hour; try 'Indexed only' or come back later."
                        if live else "Search limit reached for this hour. Please try again later.")
        elif live and global_limited("live_search"):
            v["err"] = "Live marketplace search is busy on the free server; try 'Indexed only' or come back later."
        else:
            memory.search_started()   # background scan holds off photo analysis meanwhile
            try:
                v.update(run_visual_search(request.form, request.files.get("photo"), live, f, sort, sdir))
            except search.SearchError as e:
                v["err"] = str(e)
            except MemoryError:
                app.logger.error("visual search: out of memory (rss=%sMB)", vision.rss_mb())
                v["err"] = "The free server ran short on memory for that search; please try again in a minute."
            except Exception:   # never 500 (or take the worker down) on one odd photo or page
                app.logger.exception("visual search failed")
                v["err"] = "Something went wrong analysing that image; please try another photo or link."
            finally:
                memory.search_finished()
                memory.trim()
    # GET ?hint= only fills the box (the feed links here); a live search always starts from the visitor's own click
    return render_template("search.html", form=request.form if request.method == "POST" else request.args, **v)


def run_visual_search(form, up, live, f=None, sort="sim", sdir="desc"):
    import base64
    data = up.read() if up and up.filename else None
    if not data and not (form.get("image_url") or "").strip():
        return run_text_search(form, live, f or facets.parse_args({}), sort, sdir)
    qf, product, img_url = search.resolve_query(upload=data, url=form.get("image_url"))
    data = None   # drop the raw upload (up to 7 MB) before the live search allocates more
    show_fakes = bool(form.get("show_fakes"))
    tags = tagger.tag(qf.get("emb"))
    plan = search.plan_live(tags, form.get("hint", ""), product)
    f = f or facets.parse_args({})
    plan["facets"] = f if facets.active(f) else None     # live sources drop non-matching gender/size before photos are fetched
    icands = search.indexed_candidates(include_quarantined=show_fakes)
    if facets.active(f):
        icands = [c for c in icands if facets.row_ok(c, f)]
    indexed = search.rank_live(qf, icands, plan, show_fakes=True) if plan.get("category") else search.rank(qf, icands)
    out = {"qthumb": "data:image/jpeg;base64," + base64.b64encode(qf["thumb"]).decode(), "tags": tags, "plan": plan,
           "product": product, "n_indexed": len(indexed),
           "mode": "CLIP + colour + hash" if qf.get("emb") is not None else "colour + hash (CLIP unavailable)"}
    if live and plan["queries"]:
        cands, info = search.live_candidates(qf, plan)
        out["live"] = search.rank_live(qf, cands, plan, show_fakes=show_fakes)
        out["info"] = info
        out["results"] = search.merge_results(indexed, out["live"], need_category=bool(plan.get("category")),
                                              brand=plan["brand"] if plan.get("brand_source") in ("hint", "product page") else None)
        app.logger.info("live search %s: %s", plan.get("q_en") or plan.get("detected"), info)
    else:
        out["results"] = indexed
        if live:
            out["err"] = "Couldn't tell what the item is; add a brand or keyword hint (e.g. 'Stone Island jacket') for a live search."
    out["results"] = finish_results(out["results"], sort, sdir)
    token = search.save_search_ref(qf, img_url)
    out["prefill"] = search.watch_prefill(plan, product, token)
    return out


def finish_results(rows, sort, sdir):
    """What every result list needs before it is shown: English titles, auction time left, shipping, gender / size, order."""
    translate.annotate(rows, timeout=4)   # the ranked results shown: one batched request, cache first
    auctions.annotate(rows)
    shipping.annotate(rows, country_pref())
    return sorting.sort_search(facets.annotate(rows), sort, sdir)


def run_text_search(form, live, f, sort, sdir):
    """/search without a photo: the typed words against the marketplaces and the stored listings."""
    text, fixed = search.fix_text(form.get("hint"))
    out = search.text_search(text, f, live, bool(form.get("show_fakes")), country=country_pref())
    out["results"] = finish_results(out["results"], sort, sdir)
    app.logger.info("typed search %s: %s", out["plan"].get("q_en"), out["info"])
    return {**out, "qfix": fixed, "text_only": True, "mode": "words in the title",
            "n_indexed": sum(1 for r in out["results"] if not r.get("live")),
            "prefill": search.watch_prefill(out["plan"])}


@app.post("/api/search")
def api_search():
    if limited("search"):
        return jsonify({"error": "rate limited"}), 429
    j = request.get_json(silent=True)
    j = j if isinstance(j, dict) else {}
    live = str(request.values.get("live") or j.get("live") or "") in ("1", "true", "yes")
    if live and limited("live_search"):
        return jsonify({"error": "live search rate limited (12/hour)"}), 429
    if live and global_limited("live_search"):
        return jsonify({"error": "live search is busy on the free server; try indexed search or come back later"}), 429
    memory.search_started()
    try:
        return _api_search(j, live)
    except search.SearchError as e:
        return jsonify({"error": str(e)}), 400
    except Exception:
        app.logger.exception("api search failed")
        return jsonify({"error": "internal error analysing that image"}), 500
    finally:
        memory.search_finished()
        memory.trim()


def _api_search(j, live):
    up = request.files.get("photo")
    data, url = up.read() if up and up.filename else None, request.form.get("image_url") or j.get("image_url")
    hint = str(request.form.get("hint") or j.get("hint") or "")
    typed, fixed = not data and not url and bool(hint.strip()), None
    k = min(30, request.args.get("k", 12, type=int))
    f = facets.parse_args({**{k: j.get(k) for k in FACET_KEYS if j.get(k) is not None},
                           **request.values.to_dict()})
    sort, sdir = sorting.parse_search({"sort": request.values.get("sort") or j.get("sort"),
                                       "dir": request.values.get("dir") or j.get("dir")})
    country = shipping.norm_country(request.values.get("country") or j.get("country") or country_pref())
    if typed:
        text, fixed = search.fix_text(hint)
        out = search.text_search(text, f, live, k=k, country=country)
        res, plan, info, tags, mode = out["results"], out["plan"], out["info"], None, "text"
    else:
        qf, product, _ = search.resolve_query(upload=data, url=url)
        tags = tagger.tag(qf.get("emb"))
        plan = search.plan_live(tags, hint, product)
        plan["facets"] = f if facets.active(f) else None
        icands = search.indexed_candidates()
        if facets.active(f):
            icands = [c for c in icands if facets.row_ok(c, f)]
        res, info = (search.rank_live(qf, icands, plan, k=k, show_fakes=True) if plan.get("category") else search.rank(qf, icands, k=k)), None
        if live and plan["queries"]:
            cands, info = search.live_candidates(qf, plan)
            res = search.merge_results(res, search.rank_live(qf, cands, plan), k=k, need_category=bool(plan.get("category")),
                                       brand=plan["brand"] if plan.get("brand_source") in ("hint", "product page") else None)
        mode = "clip" if qf.get("emb") is not None else "hash+color"
    translate.annotate(res, timeout=4)
    auctions.annotate(res)
    shipping.annotate(res, country)
    for r in res:
        r["ship"] = shipping.summary(r["ship"])
    res = _json_titles(sorting.sort_search(facets.annotate(res), sort, sdir))
    keep = ("platform", "title", "title_en", "title_original", "translated", "price", "url", "image", "verdict", "auth_score", "sim", "parts", "watch_id", "live",
            "gender", "size", "size_eq", "ship", "auction", "location")
    results = []
    for r in res:
        d = {k_: r.get(k_) for k_ in keep}
        d["url"], d["image"] = safe_http_url(d.get("url")), safe_http_url(d.get("image"))
        results.append(d)
    return jsonify({"mode": mode, "detected": tags, "q_corrected": fixed,
                    "sort": sort, "dir": sdir, "filters": _filters_json(f), "auto_translate": translate_pref(),
                    "count": len(res), "ship_country": country,
                    "plan": {k_: plan[k_] for k_ in ("brand", "brand_source", "category", "color", "q_en", "q_jp", "queries")},
                    "live": info, "results": results})


@app.post("/api/appraise")
def api_appraise():
    """Score one listing from its name, price and address (browser extension, extension/). Stores nothing."""
    if limited("appraise"):
        return jsonify({"error": "That's 60 checks this hour. Please try again later."}), 429
    j = request.get_json(silent=True) if (request.content_length or 0) <= 8192 else None
    if not isinstance(j, dict):
        return jsonify({"error": "Send the listing as a small JSON object."}), 400
    try:
        return jsonify(appraise.appraise(j))
    except appraise.AppraiseError as e:
        return jsonify({"error": str(e)}), 400


@app.route("/settings", methods=["GET", "POST"])
def settings():
    """Display preferences are public (cookie only). Alert destinations stay admin-only."""
    if request.method == "POST" and request.form.get("display"):
        v, i = request.form.get("view"), request.form.get("img_size")
        v = v if v in VIEWS else DEFAULT_VIEW
        i = i if i in IMG_SIZES else DEFAULT_IMG
        flash("Display preferences saved.")
        resp = redirect(url_for("settings"))
        if "auto_translate" in request.form:   # hidden 0 + checkbox 1: the last value wins; absent = leave unchanged
            resp.set_cookie("ds_translate", "1" if request.form.getlist("auto_translate")[-1] == "1" else "0",
                            max_age=DISPLAY_MAX_AGE, samesite="Lax", path="/", secure=COOKIE_SECURE)
        resp.set_cookie("ds_view", v, max_age=DISPLAY_MAX_AGE, samesite="Lax", path="/", secure=COOKIE_SECURE)
        resp.set_cookie("ds_img_size", i, max_age=DISPLAY_MAX_AGE, samesite="Lax", path="/", secure=COOKIE_SECURE)
        return resp
    if request.method == "POST" and not is_admin():
        if not ADMIN_PW:
            abort(403)
        return redirect(url_for("login", next=request.path))
    if request.method == "POST":
        for k in ("discord_webhook", "generic_webhook"):
            v = request.form.get(k, "").strip()
            if v == "__clear__":
                db.set_setting(k, "")
            elif v:
                try:
                    alerts.check_webhook(v, discord=(k == "discord_webhook"))
                except Exception:
                    flash("That webhook URL is not allowed. Use an https Discord webhook, or any public https URL for the generic webhook.")
                    return redirect(url_for("settings"))
                db.set_setting(k, v)
        if request.form.get("test"):
            fake = {"id": "test", "title": "Deal Sniper test alert", "price": 100, "platform": "Test",
                    "url": request.host_url, "image": "", "condition": "", "location": ""}
            m = {"market": 200, "discount": 0.5, "net_profit": 60, "roi": 0.6, "confidence": 1, "score": 99,
                 "sell_on": "grailed"}
            res = alerts.send({"id": 0, "name": "Test"}, fake, m, {"verdict": "Verified Lead", "score": 90})
            flash("Test sent: " + (", ".join(f"{c} {s}" for c, s in res) or "no destinations set"))
        return redirect(url_for("settings"))
    return render_template("settings.html", discord=alerts.mask(db.get_setting("discord_webhook")),
                           generic=alerts.mask(db.get_setting("generic_webhook")), fees=scoring.FEES)


def _filters_json(f):
    return {"gender": f["gender"] or None, "size": f["size"] or None, "q": f["q"] or None,
            "min_price": f["min_price"], "max_price": f["max_price"], "auction": bool(f.get("auction")), "platform": f["platform"] or None}


def _json_titles(rows):
    """JSON title fields: `title` = what the site shows (English when auto-translate is on and a translation exists),
    `title_en` = the English title ('' if none), `title_original` = the marketplace's own title, `translated` = bool."""
    on = translate_pref()
    out = []
    for r in rows:
        d = {k: r.get(k) for k in r}
        d["title_original"] = r.get("title") or ""
        d["title_en"] = r.get("title_en") or ""
        d["translated"] = translate.is_translated(r)
        d["title"] = translate.display_title(r, on)
        out.append(d)
    return out


@app.route("/feed.json")
def feed():
    f = facets.parse_args(request.args)
    limit = min(100, request.args.get("limit", 50, type=int))
    wid, min_score = request.args.get("watch", type=int), request.args.get("min_score", 0, type=float)
    rows = scan.search_deals(f, wid, min_score=min_score) if f["q"] else \
        scan.top_deals(wid, limit=400 if facets.active(f) else limit, min_score=min_score, platform=f["platform"])
    rows = facets.apply(rows, f)
    if not f["q"]:
        rows = rows[:limit]
    country = country_pref()
    shipping.localize(rows, country, {w["id"]: w for w in db.get_watches()})
    if f["q"]:
        rows = sorting.cheapest_match(rows)[:limit]
    for r in rows:
        r["ship"] = shipping.summary(r["ship"])
    sort, sdir = sorting.parse(request.args)
    rows = sorting.sort_rows(rows, sort, sdir)
    rows = _json_titles(rows)
    keep = ("watch", "platform", "title", "title_en", "title_original", "translated", "price", "shipping", "condition", "size", "size_eq", "gender", "url", "image", "location",
            "first_seen", "score", "math", "ship", "verdict", "auth_score", "reasons", "auction")
    w = db.get_watch(wid) if wid else None
    text = f.get("q_used") or f["q"]
    deals = []
    for r in rows:
        d = {k: r.get(k) for k in keep}
        d["url"], d["image"] = safe_http_url(d.get("url")), safe_http_url(d.get("image"))
        deals.append(d)
    return jsonify({"generated": time.time(), "sort": sort, "dir": sdir, "auto_translate": translate_pref(),
                    "filters": _filters_json(f), "q_corrected": facets.corrected(f), "ship_country": country,
                    "deals": deals})


@app.route("/api/suggest")
def api_suggest():
    """Search-bar autofill word list (brands, models, garments with live deal counts, and the watches). Ranked in the browser."""
    resp = jsonify(suggest.payload(db.get_watches()))
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@app.route("/shipping", methods=["GET", "POST"])
def shipping_page():
    """Delivery-country picker (cookie, public, no login) + how the shipping predictor works."""
    if request.method == "POST":
        c = shipping.norm_country(request.form.get("country"))
        flash(f"Delivery country set to {shipping.COUNTRIES[c][0]}. Shipping estimates and net flip profit now use it.")
        resp = redirect(safe_next(request.form.get("next"), url_for("shipping_page")))
        resp.set_cookie("ds_country", c, max_age=DISPLAY_MAX_AGE, samesite="Lax", path="/", secure=COOKIE_SECURE)
        return resp
    c = country_pref()
    samples = []
    for cat in ("t-shirt", "hoodie", "jeans", "jacket", "leather jacket", "low-top sneakers", "combat boots", "tote bag"):
        row = {"category": cat}
        for plat, origin in (("Yahoo JP", "jp"), ("Bunjang", "kr")):
            row[origin] = shipping.quote({"platform": plat, "title": cat, "price": 300, "shipping": None}, c)
        samples.append(row)
    return render_template("shipping.html", options=shipping.country_options(), country=c, info=shipping.COUNTRIES[c],
                           samples=samples)


@app.post("/api/ship_quote")
def api_ship_quote():
    """Shipping + import estimates for up to 100 listings ({platform, title, en, price}) to ?country= / the cookie
    country. The Saved page uses it (saved listings live in the browser)."""
    j = request.get_json(silent=True)
    j = j if isinstance(j, dict) else {}
    country = shipping.norm_country(j.get("country") or country_pref())
    out = []
    for it in (j.get("items") or [])[:100]:
        if not isinstance(it, dict):
            out.append(None)
            continue
        try:
            price = float(it.get("price")) if it.get("price") is not None else 0.0
        except (TypeError, ValueError):
            price = 0.0
        q = shipping.quote({"platform": str(it.get("platform") or "")[:40], "title": str(it.get("title") or "")[:300],
                            "title_en": str(it.get("en") or "")[:300], "price": price, "shipping": _num_or_none(it.get("ship"))},
                           country)
        s = shipping.summary(q)
        if s:
            s["note"] = shipping.breakdown(q)
        out.append(s)
    return jsonify({"country": country, "country_name": shipping.COUNTRIES[country][0], "quotes": out})


@app.post("/api/listing_status")
def api_listing_status():
    """Which of these saved listings have sold or ended ({urls: [...]}, up to 500). The Saved page uses it. Listings not
    checked in the last hour are queued; `pending` says how many, so the page can ask again."""
    j = request.get_json(silent=True)
    urls = j.get("urls") if isinstance(j, dict) else None
    urls = [u for u in urls if isinstance(u, str) and len(u) <= 500][:500] if isinstance(urls, list) else []
    found, pending = availability.statuses(urls)
    return jsonify({"gone": {u: availability.LABELS[s] for u, s in found.items() if s in availability.LABELS}, "pending": pending, "checker": availability.checker()})


def _num_or_none(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 0 <= f < 10000 else None


@app.route("/saved")
def saved():
    """Listings the visitor bookmarked. They live in this browser's localStorage ('ds_saved'); the page only supplies the shell."""
    return render_template("saved.html")


@app.route("/sources")
def sources():
    return render_template("sources.html", status=STATUS, ebay=ebay_enabled())


app.jinja_env.globals["ebay_on"] = ebay_enabled


def _ebay_endpoint():
    """The exact URL registered on eBay's Marketplace Account Deletion page.
    Production requires EBAY_DELETION_ENDPOINT so the challenge hash does not depend on Host."""
    fixed = (os.environ.get("EBAY_DELETION_ENDPOINT") or "").strip()
    if fixed:
        return fixed
    if _PROD:
        abort(404)
    return re.sub(r"^http://", "https://", request.base_url).strip()


@app.route("/ebay/account-deletion", methods=["GET", "POST"])
def ebay_account_deletion():
    """eBay Marketplace Account Deletion webhook (required before eBay enables a Production keyset).
    GET ?challenge_code= -> {"challengeResponse": sha256(code + verification token + endpoint)}.
    POST notification -> verify X-EBAY-SIGNATURE, then blank the seller name on stored eBay listings and photos."""
    token = os.environ.get("EBAY_VERIFICATION_TOKEN", "").strip()
    if not token:
        abort(404)
    if request.method == "GET":
        code = request.args.get("challenge_code", "")
        if not code:
            abort(400)
        digest = hashlib.sha256((code + token + _ebay_endpoint()).encode()).hexdigest()
        return jsonify(challengeResponse=digest)
    if (request.content_length or 0) > 64 * 1024:
        abort(413)
    raw = request.get_data(cache=True) or b""
    try:
        ebay_notify.verify(raw, request.headers.get("X-EBAY-SIGNATURE"))
    except ebay_notify.BadSignature:
        abort(412)
    j = request.get_json(silent=True) or {}
    data = (j.get("notification") or {}).get("data") or {}
    names = [str(data.get(k)).strip() for k in ("username", "userId") if data.get(k)]
    if names:
        ph = ",".join("?" * len(names))
        with db.conn() as c:
            c.execute(f"UPDATE listings SET seller='' WHERE platform LIKE 'eBay%' AND seller IN ({ph})", names)
            c.execute(f"UPDATE photo_index SET seller='' WHERE platform LIKE 'eBay%' AND seller IN ({ph})", names)
    return "", 204


@app.route("/email-alerts", methods=["GET", "POST"])
@admin
def email_alerts_page():
    """Admin: set up the Gmail script, try one saved .eml, and see what recent alert emails contained."""
    script = None
    if request.method == "POST" and request.form.get("new_key"):
        script = email_alerts.build_script(url_for("email_alerts_ingest", _external=True, _scheme="https" if _PROD else None),
                                           email_alerts.new_key())
    elif request.method == "POST":
        up = request.files.get("eml")
        raw = up.read(email_alerts.MAX_BYTES + 1) if up and up.filename else b""
        if not raw or len(raw) > email_alerts.MAX_BYTES:
            flash("Choose a saved .eml file under 2 MB.")
        else:
            try:
                res = email_alerts.ingest(email_alerts.parse_eml(raw))
            except Exception:
                app.logger.exception("reading an uploaded email failed")
                res = {"status": "ignored", "why": "the file could not be read"}
            flash({"ok": f"Read {res.get('listings')} listing(s) from that {res.get('platform')} email.",
                   "duplicate": "That email was already read."}.get(res["status"], f"Nothing read: {res.get('why')}."))
        return redirect(url_for("email_alerts_page"))
    resp = app.make_response(render_template("email_alerts.html", script=script, has_key=email_alerts.has_key(), days=int(email_alerts.KEEP_DAYS),
                             log=email_alerts.recent_log(), items=email_alerts.overview(), sites=[s["platform"] for s in email_alerts.SITES.values()]))
    resp.headers["Cache-Control"] = "no-store"     # the script carries the key
    return resp


@app.post("/email-alerts/ingest")
def email_alerts_ingest():
    """One alert email from the owner's Gmail script, as JSON {id, from, subject, date, html}. Bearer key, no session."""
    if (request.content_length or 0) > email_alerts.MAX_BYTES:
        return jsonify({"error": "too large"}), 413
    kind, _, key = (request.headers.get("Authorization") or "").partition(" ")
    if kind.lower() != "bearer" or not email_alerts.key_ok(key.strip()):
        return jsonify({"error": "bad key"}), 401
    j = request.get_json(silent=True)
    if not isinstance(j, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    try:
        return jsonify(email_alerts.ingest(j))
    except Exception:     # one odd email must not block the ones behind it: 200 tells the script to move on
        app.logger.exception("reading an alert email failed")
        return jsonify({"status": "error"})


@app.route("/engine")
def engine():
    with db.conn() as c:
        counts = c.execute("SELECT verdict, COUNT(*) AS n FROM listings GROUP BY verdict").fetchall()
    return render_template("engine.html", counts={r["verdict"]: r["n"] for r in counts})


def _health_detail():
    """Liveness plus RAM and scan numbers for the 512 MB free instance (no secrets)."""
    rss = peak = None
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1]) // 1024
            elif line.startswith("VmHWM:"):
                peak = int(line.split()[1]) // 1024
    except OSError:
        pass
    try:
        with db.conn() as c:
            n = c.execute("SELECT COUNT(*) AS n FROM listings").fetchone()["n"]
        dbok = True
    except Exception:
        n, dbok = None, False
    return {"ok": dbok, "pid": os.getpid(), "up_s": int(time.time() - BOOT), "stage": scan.STAGE["s"],
            "db": "postgres" if db.IS_PG else "sqlite", "clip_model": vision.clip_available(),
            "clip_loaded": vision._sess is not None, "rss_mb": rss, "peak_rss_mb": peak,
            "listings": n, "scanning": sorted(_running), "search_active": memory.search_active(),
            "translate": translate.stats(), "availability": availability.stats() if dbok else None,
            "ebay": {"keys": ebay_enabled(), "deletion_webhook": bool(os.environ.get("EBAY_VERIFICATION_TOKEN"))}}


@app.route("/healthz")
def healthz():
    """Public liveness is only {ok}. Admin sees the RAM payload used after deploys."""
    detail = _health_detail()
    body = detail if is_admin() else {"ok": detail["ok"]}
    return jsonify(body), (200 if detail["ok"] else 503)


def _inline_poller():
    """DS_INLINE_POLLER=1 runs the poller inside the web process (Render free has no workers)."""
    import poller
    time.sleep(int(os.environ.get("DS_POLLER_START_DELAY", "60")))   # let the boot (and any first search) settle
    while True:
        try:
            for w in db.get_watches(enabled_only=True):
                # don't stack a scan on top of a live search, or start one before RAM settles (512 MB)
                memory.wait_until_settled(max_wait=600)
                if poller.due(w, time.time()) and w["id"] not in _running:
                    _running.add(w["id"])
                    try:
                        run_scan(w)
                    finally:
                        _running.discard(w["id"])
        except Exception as e:
            app.logger.warning("poller error: %s", e)
        time.sleep(60)


def _mem_sampler():
    """Logs RSS once a second while it is high, with what the process is doing (free-tier OOM forensics)."""
    last = 0
    while True:
        r = vision.rss_mb() or 0
        if r >= 300 and (r - last >= 15 or r < last - 15):
            app.logger.warning("rss=%sMB stage=%s threads=%s", r, scan.STAGE["s"], threading.active_count())
            last = r
        time.sleep(0.5)


def _translate_paused():
    """The backfill stands down while a visitor search / scan photo analysis is running or just finished."""
    return memory.settling() or search.live_busy()


_background = {"pid": None}


def start_background():
    """Start the memory sampler, translation backfill, sold checks and poller, once per process.
    Must run in the process that answers requests, because they share memory with it (search pauses, queued checks, "scanning…").
    Render preloads the app (gunicorn --preload): threads started on import stay in the master process and the worker has
    none. So gunicorn.conf.py calls this in the worker, and nothing starts on import."""
    if _background["pid"] == os.getpid():
        return
    _background["pid"] = os.getpid()
    threading.Thread(target=_mem_sampler, daemon=True).start()
    if os.environ.get("DS_TRANSLATE_BACKFILL", "1") == "1" and translate.REMOTE:
        threading.Thread(target=translate.backfill_loop, kwargs={"should_pause": _translate_paused},
                         daemon=True, name="translate-backfill").start()
    if os.environ.get("DS_INLINE_POLLER") == "1":
        threading.Thread(target=availability.loop, kwargs={"should_pause": memory.settling, "tight": vision.memory_tight},
                         daemon=True, name="availability").start()
        threading.Thread(target=_inline_poller, daemon=True, name="poller").start()


if __name__ == "__main__":
    start_background()
    app.run(debug=False, port=int(os.environ.get("PORT", 5055)))
