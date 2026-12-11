"""Deal Sniper web dashboard."""
import json, os, secrets, threading, time
from functools import wraps

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for

from dealsniper import alerts, db, scan, scoring, seeds
from dealsniper.sources import STATUS, ebay_enabled

app = Flask(__name__)
app.secret_key = os.environ.get("DS_SECRET_KEY") or secrets.token_hex(16)
ADMIN_PW = os.environ.get("DS_ADMIN_PASSWORD", "")
db.init()
seeds.seed(db)
_running = set()


def admin(f):
    """Read-only pages are public; anything that changes state needs the admin
    password when DS_ADMIN_PASSWORD is set (always set it when deployed)."""
    @wraps(f)
    def w(*a, **k):
        if ADMIN_PW and not session.get("admin"):
            return redirect(url_for("login", next=request.path))
        return f(*a, **k)
    return w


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


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if ADMIN_PW and secrets.compare_digest(request.form.get("pw", ""), ADMIN_PW):
            session["admin"] = True
            return redirect(request.args.get("next") or url_for("index"))
        flash("Wrong password")
    return render_template("login.html")


@app.route("/")
def index():
    wid = request.args.get("watch", type=int)
    niche = request.args.get("niche")
    deals = scan.top_deals(wid, limit=150)
    if niche:
        deals = [d for d in deals if (db.get_watch(d["watch_id"]) or {}).get("niche") == niche]
    alert_ids = set()
    for d in deals:
        w = db.get_watch(d["watch_id"]) or {}
        d["is_alert"] = bool(d["math"]) and scoring.is_alert(d["math"], w)
    return render_template("index.html", deals=deals, watches=db.get_watches(), wid=wid, niche=niche,
                           running=_running)


@app.route("/watch/<int:wid>")
def watch(wid):
    w = db.get_watch(wid) or abort(404)
    with db.conn() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT * FROM listings WHERE watch_id=? AND last_seen >= ? ORDER BY ok DESC, score DESC",
            (wid, (w.get("last_scan") or 0) - 3600))]
        base = scoring.baseline(scoring.comp_pool(db.comp_rows(c, wid), w), w.get("ask_to_sale"))
    for r in rows:
        r["math"] = json.loads(r["math"] or "{}")
    w["status"] = json.loads(w.get("last_status") or "{}")
    return render_template("watch.html", w=w, rows=rows, base=base, running=_running)


def _form_to_watch(f):
    def num(k):
        v = (f.get(k) or "").strip()
        return float(v) if v else None
    try:
        sources = json.loads(f.get("sources") or "{}")
    except ValueError:
        sources = None
    return {"name": f.get("name", "").strip() or "Untitled", "niche": f.get("niche"),
            "query": f.get("query", "").strip(), "must_include": f.get("must_include", "").strip(),
            "exclude": f.get("exclude", "").strip(), "sources": sources,
            "resell_platform": f.get("resell_platform", "ebay"), "ship_out": num("ship_out") or 0,
            "default_ship_in": num("default_ship_in") or 0, "market_override": num("market_override"),
            "min_discount": (num("min_discount") or 20) / 100, "min_profit": num("min_profit") or 0,
            "min_confidence": (num("min_confidence") or 45) / 100, "max_price": num("max_price"), "retail": num("retail"),
            "ask_to_sale": (num("ask_to_sale") or 85) / 100, "sizes": f.get("sizes", "").strip(),
            "import_ship": num("import_ship") if num("import_ship") is not None else 35,
            "import_duty": (num("import_duty") if num("import_duty") is not None else 15) / 100,
            "interval_min": int(num("interval_min") or 10), "enabled": 1 if f.get("enabled") else 0}


@app.route("/watches/new", methods=["GET", "POST"])
@app.route("/watch/<int:wid>/edit", methods=["GET", "POST"])
@admin
def edit_watch(wid=None):
    w = db.get_watch(wid) if wid else {"sources": {"grailed": {"paths": []}, "poshmark": {"brand": "", "query": ""}},
                                         "resell_platform": "grailed", "niche": "footwear", "import_ship": 35, "import_duty": 0.15,
                                         "min_discount": 0.25, "min_profit": 50,
                                         "min_confidence": 0.45, "interval_min": 10, "enabled": 1,
                                         "ship_out": 15, "default_ship_in": 0}
    if request.method == "POST":
        d = _form_to_watch(request.form)
        if d["sources"] is None:
            flash("Sources must be valid JSON")
            return render_template("edit.html", w={**w, **request.form}, fees=scoring.FEES, status=STATUS)
        wid = db.save_watch(d, wid)
        return redirect(url_for("watch", wid=wid))
    return render_template("edit.html", w=w, fees=scoring.FEES, status=STATUS)


@app.post("/watch/<int:wid>/delete")
@admin
def delete(wid):
    db.delete_watch(wid)
    return redirect(url_for("index"))


@app.post("/watch/<int:wid>/scan")
@admin
def scan_now(wid):
    w = db.get_watch(wid) or abort(404)
    if wid not in _running:
        _running.add(wid)

        def job():
            try:
                scan.run_watch(w)
            finally:
                _running.discard(wid)
        threading.Thread(target=job, daemon=True).start()
    return redirect(url_for("watch", wid=wid))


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
                 "sell_on": "ebay"}
            res = alerts.send({"id": 0, "name": "Test"}, fake, m)
            flash("Test sent: " + (", ".join(f"{c} {s}" for c, s in res) or "no destinations set"))
        return redirect(url_for("settings"))
    return render_template("settings.html", discord=alerts.mask(db.get_setting("discord_webhook")),
                           generic=alerts.mask(db.get_setting("generic_webhook")), fees=scoring.FEES,
                           status=STATUS, ebay=ebay_enabled())


@app.route("/feed.json")
def feed():
    rows = scan.top_deals(request.args.get("watch", type=int), limit=request.args.get("limit", 50, type=int),
                          min_score=request.args.get("min_score", 0, type=float))
    keep = ("watch", "platform", "title", "price", "shipping", "condition", "url", "image", "location",
            "first_seen", "score", "math")
    return jsonify({"generated": time.time(), "deals": [{k: r.get(k) for k in keep} for r in rows]})


@app.route("/sources")
def sources():
    return render_template("sources.html", status=STATUS, ebay=ebay_enabled())


def _inline_poller():
    """DS_INLINE_POLLER=1 runs the poller inside the web process (Render's free tier
    has no background workers). Keep the service awake with an external ping."""
    import poller
    while True:
        try:
            poller.run_due()
        except Exception as e:  # keep polling
            app.logger.warning("poller error: %s", e)
        time.sleep(60)


if os.environ.get("DS_INLINE_POLLER") == "1":
    threading.Thread(target=_inline_poller, daemon=True).start()


@app.route("/healthz")
def healthz():
    return "ok"


if __name__ == "__main__":
    app.run(debug=False, port=int(os.environ.get("PORT", 5055)))
