"""Deal Sniper web app: public, read-mostly, rate-limited by IP hash."""
import hashlib, json, os, secrets, threading, time
from functools import wraps

from flask import (Flask, Response, abort, flash, jsonify, redirect, render_template, request, session, url_for)

from dealsniper import alerts, authenticity, db, scan, scoring, search, seeds, sorting, vision
from dealsniper.sources import STATUS, ebay_enabled

app = Flask(__name__)
app.secret_key = os.environ.get("DS_SECRET_KEY") or secrets.token_hex(16)
app.config["MAX_CONTENT_LENGTH"] = 7 * 1024 * 1024
ADMIN_PW = os.environ.get("DS_ADMIN_PASSWORD", "")
SALT = os.environ.get("DS_IP_SALT") or app.secret_key
MAX_WATCHES = int(os.environ.get("DS_MAX_WATCHES", "40"))
LIMITS = {"scan": (4, 3600), "search": (20, 3600), "live_search": (4, 3600), "watch": (3, 86400),
          "ref": (12, 86400)}
db.init()
seeds.seed(db)
_running = set()
SCAN_LOCK = threading.Lock()  # one scan at a time (CPU/RAM on the free tier)


def ip_hash():
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
    return hashlib.sha256((SALT + ip).encode()).hexdigest()[:24]


def limited(kind):
    if is_admin():
        return False
    n, win = LIMITS[kind]
    return not db.rate_ok(ip_hash(), kind, n, win)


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


@app.context_processor
def ctx():
    def sort_header(key, label=None):
        return sorting.header(key, *sorting.parse(request.args), request.path, request.args, label)
    return {"is_admin": is_admin(), "clip": vision.clip_available(), "sort_header": sort_header,
            "sort_columns": sorting.COLUMNS}


@app.template_filter("money")
def money(v):
    return "—" if v is None else f"${v:,.0f}"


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
        return scan.run_watch(w)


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
        if ADMIN_PW and secrets.compare_digest(request.form.get("pw", ""), ADMIN_PW):
            session["admin"] = True
            return redirect(request.args.get("next") or url_for("index"))
        flash("Wrong password")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.pop("admin", None)
    return redirect(url_for("index"))


@app.route("/")
def index():
    niche = request.args.get("niche")
    deals = scan.top_deals(None, limit=150)
    watches = {w["id"]: w for w in db.get_watches()}
    if niche:
        deals = [d for d in deals if d.get("niche") == niche]
    sort, sdir = sorting.parse(request.args)
    deals = sorting.sort_rows(deals, sort, sdir)
    for d in deals:
        d["is_alert"] = bool(d["math"].get("market")) and scoring.is_alert(d["math"], watches.get(d["watch_id"], {}))
    with db.conn() as c:
        q = c.execute("SELECT COUNT(*) AS n FROM listings WHERE verdict=?", (authenticity.QUARANTINE,)).fetchone()["n"]
        f = c.execute("SELECT COUNT(*) AS n FROM listings WHERE verdict=?", (authenticity.NOISE,)).fetchone()["n"]
    return render_template("index.html", deals=deals, watches=list(watches.values()), niche=niche, sort=sort, sdir=sdir,
                           running=_running, nq=q, nf=f)


@app.route("/watch/<int:wid>")
def watch(wid):
    w = db.get_watch(wid) or abort(404)
    tab = request.args.get("tab", "deals")
    with db.conn() as c:
        rows = c.execute("SELECT * FROM listings WHERE watch_id=? AND last_seen >= ? ORDER BY COALESCE(score,-1) DESC, COALESCE(auth_score,-1) DESC",
                         (wid, (w.get("last_scan") or 0) - 3600)).fetchall()
        base = scoring.baseline(scoring.comp_pool(db.comp_rows(c, wid), w), w.get("ask_to_sale"))
        refs = c.execute("SELECT id, source, image_url FROM refs WHERE watch_id=? ORDER BY id", (wid,)).fetchall()
    for r in rows:
        r["math"] = json.loads(r["math"] or "{}")
        r["reasons"] = json.loads(r["reasons"] or "[]")
    good = [r for r in rows if r["verdict"] in authenticity.COMP_OK]
    bad = [r for r in rows if r["verdict"] not in authenticity.COMP_OK]
    bad.sort(key=lambda r: (r["verdict"] != authenticity.QUARANTINE, r["auth_score"] or 0))
    sort, sdir = sorting.parse(request.args)
    good = sorting.sort_rows(good, sort, sdir)
    bad = sorting.sort_rows(bad, sort, sdir)
    w["status"] = json.loads(w.get("last_status") or "{}")
    return render_template("watch.html", w=w, rows=good if tab == "deals" else bad, tab=tab, base=base, sort=sort, sdir=sdir,
                           running=_running, refs=refs, n_good=len(good), n_bad=len(bad))


def _form_to_watch(f):
    def num(k):
        v = (f.get(k) or "").strip().replace("$", "").replace(",", "")
        try:
            return float(v) if v else None
        except ValueError:
            return None
    try:
        sources = json.loads(f.get("sources") or "{}")
        assert isinstance(sources, dict) and set(sources) <= {"grailed", "poshmark", "yahoojp", "ebay"}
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
            "import_ship": num("import_ship") if num("import_ship") is not None else 35,
            "import_duty": (num("import_duty") if num("import_duty") is not None else 15) / 100,
            "interval_min": max(15, int(num("interval_min") or 30)), "enabled": 1 if f.get("enabled") else 0}


def _sources_from_simple(f):
    """Public form: build sources from plain fields instead of JSON."""
    src = {}
    if f.get("grailed_paths"):
        src["grailed"] = {"paths": [p.strip().strip("/") for p in f["grailed_paths"].split(",") if p.strip()][:3]}
    if f.get("poshmark_brand"):
        src["poshmark"] = {"brand": f["poshmark_brand"].strip().replace(" ", "_"), "query": f.get("query", "").strip()}
    if f.get("yahoojp_query"):
        src["yahoojp"] = {"query": f["yahoojp_query"].strip()}
    return src


@app.route("/watches/new", methods=["GET", "POST"])
def new_watch():
    blank = {"sources": {}, "resell_platform": "grailed", "niche": "footwear", "import_ship": 35, "import_duty": 0.15,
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
            return render_template("edit.html", w={**blank, **request.form}, fees=scoring.FEES, new=True)
        d["created_by"] = ip_hash()
        wid = db.save_watch(d)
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
        start_scan(db.get_watch(wid))
        return redirect(url_for("watch", wid=wid))
    return render_template("edit.html", w=blank, fees=scoring.FEES, new=True)


@app.route("/watch/<int:wid>/edit", methods=["GET", "POST"])
@admin
def edit_watch(wid):
    w = db.get_watch(wid) or abort(404)
    if request.method == "POST":
        d = _form_to_watch(request.form)
        if d["sources"] is None:
            flash("Sources must be valid JSON with grailed/poshmark/yahoojp/ebay keys")
            return render_template("edit.html", w={**w, **request.form}, fees=scoring.FEES, new=False)
        db.save_watch(d, wid)
        return redirect(url_for("watch", wid=wid))
    return render_template("edit.html", w=w, fees=scoring.FEES, new=False)


@app.post("/watch/<int:wid>/delete")
@admin
def delete(wid):
    db.delete_watch(wid)
    return redirect(url_for("index"))


@app.post("/watch/<int:wid>/scan")
def scan_now(wid):
    w = db.get_watch(wid) or abort(404)
    if w.get("last_scan") and time.time() - w["last_scan"] < 300 and not is_admin():
        flash("This watch was scanned in the last 5 minutes; results below are fresh.")
    elif limited("scan"):
        flash("Scan limit reached (4 per hour). The background poller keeps every watch fresh anyway.")
    elif not start_scan(w):
        flash("Already scanning.")
    else:
        flash("Scan started. It takes 1–3 minutes (photos are analysed on a small free server); refresh shortly.")
    return redirect(url_for("watch", wid=wid))


@app.post("/watch/<int:wid>/refs")
def add_refs(wid):
    db.get_watch(wid) or abort(404)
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
@admin
def delete_ref(rid):
    with db.conn() as c:
        r = c.execute("SELECT watch_id FROM refs WHERE id=?", (rid,)).fetchone() or abort(404)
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
    results, err, qthumb, mode = None, None, None, None
    if request.method == "POST":
        live = bool(request.form.get("live_keywords"))
        if limited("search") or (live and limited("live_search")):
            err = "Search limit reached for this hour. Please try again later."
        else:
            try:
                up = request.files.get("photo")
                qf = search.query_features(upload=up.read() if up and up.filename else None,
                                           url=request.form.get("image_url"))
                cands = search.indexed_candidates(include_quarantined=bool(request.form.get("show_fakes")))
                if live:
                    cands += search.live_candidates(request.form["live_keywords"][:80],
                                                    (request.form.get("live_brand") or "").strip().replace(" ", "_") or None)
                results = search.rank(qf, cands)
                import base64
                qthumb = "data:image/jpeg;base64," + base64.b64encode(qf["thumb"]).decode()
                mode = "CLIP + colour + hash" if qf.get("emb") is not None else "colour + hash (CLIP unavailable)"
            except search.SearchError as e:
                err = str(e)
    return render_template("search.html", results=results, err=err, qthumb=qthumb, mode=mode, form=request.form)


@app.post("/api/search")
def api_search():
    if limited("search"):
        return jsonify({"error": "rate limited"}), 429
    try:
        up = request.files.get("photo")
        qf = search.query_features(upload=up.read() if up and up.filename else None,
                                   url=request.form.get("image_url") or (request.get_json(silent=True) or {}).get("image_url"))
    except search.SearchError as e:
        return jsonify({"error": str(e)}), 400
    res = search.rank(qf, search.indexed_candidates(), k=int(request.args.get("k", 12)))
    keep = ("platform", "title", "price", "url", "image", "verdict", "auth_score", "sim", "parts", "watch_id")
    return jsonify({"mode": "clip" if qf.get("emb") is not None else "hash+color",
                    "results": [{k: r.get(k) for k in keep} for r in res]})


@app.route("/settings", methods=["GET", "POST"])
@admin
def settings():
    if request.method == "POST":
        for k in ("discord_webhook", "generic_webhook"):
            v = request.form.get(k, "").strip()
            if v == "__clear__":
                db.set_setting(k, "")
            elif v:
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


@app.route("/feed.json")
def feed():
    rows = scan.top_deals(request.args.get("watch", type=int), limit=min(100, request.args.get("limit", 50, type=int)),
                          min_score=request.args.get("min_score", 0, type=float))
    sort, sdir = sorting.parse(request.args)
    rows = sorting.sort_rows(rows, sort, sdir)
    keep = ("watch", "platform", "title", "price", "shipping", "condition", "size", "url", "image", "location",
            "first_seen", "score", "math", "verdict", "auth_score", "reasons")
    return jsonify({"generated": time.time(), "sort": sort, "dir": sdir,
                    "deals": [{k: r.get(k) for k in keep} for r in rows]})


@app.route("/sources")
def sources():
    return render_template("sources.html", status=STATUS, ebay=ebay_enabled())


@app.route("/engine")
def engine():
    with db.conn() as c:
        counts = c.execute("SELECT verdict, COUNT(*) AS n FROM listings GROUP BY verdict").fetchall()
    return render_template("engine.html", counts={r["verdict"]: r["n"] for r in counts})


@app.route("/healthz")
def healthz():
    """Liveness + a few numbers for the 512 MB free instance (no secrets)."""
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
    return jsonify({"ok": dbok, "db": "postgres" if db.IS_PG else "sqlite", "clip_model": vision.clip_available(),
                    "clip_loaded": vision._sess is not None, "rss_mb": rss, "peak_rss_mb": peak,
                    "listings": n, "scanning": sorted(_running)}), (200 if dbok else 503)


def _inline_poller():
    """DS_INLINE_POLLER=1 runs the poller inside the web process (Render free has no workers)."""
    import poller
    time.sleep(20)
    while True:
        try:
            for w in db.get_watches(enabled_only=True):
                if poller.due(w, time.time()) and w["id"] not in _running:
                    _running.add(w["id"])
                    try:
                        run_scan(w)
                    finally:
                        _running.discard(w["id"])
        except Exception as e:
            app.logger.warning("poller error: %s", e)
        time.sleep(60)


if os.environ.get("DS_INLINE_POLLER") == "1":
    threading.Thread(target=_inline_poller, daemon=True).start()


if __name__ == "__main__":
    app.run(debug=False, port=int(os.environ.get("PORT", 5055)))
