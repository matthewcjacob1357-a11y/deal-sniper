"""Ended auctions and sold items leave every listing surface; Saved and the deal page say so. No network."""
import json, os, sys, time, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

from dealsniper import auctions, availability as av, db, scan, search, sources, suggest
from dealsniper.fetch import Blocked

GR = "https://www.grailed.com/listings/%d"
SHOP = "https://ec.2ndstreetusa.com/products/%d"
MATH = json.dumps({"market": 500.0, "net_profit": 90.0, "discount": 0.3, "cost": 310.0, "roi": 0.2, "fees": 50.0, "ship_out": 15.0,
                   "import_cost": 0.0, "confidence": 0.8, "score": 50, "sell_on": "grailed", "comps": 9})
YJ = "https://auctions.yahoo.co.jp/jp/auction/v%d"


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("DS_INLINE_POLLER", "0")
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    db._local.c = None
    db.init()
    for x in (av._want, av._seen, av._cooldown, av._missing):
        x.clear()
    import app
    yield app.app.test_client()
    db._local.c = None


def add(wid, i, url, platform="Grailed", ends=None, seen=None, score=50, **kw):
    now = time.time()
    row = {"watch_id": wid, "id": f"x-{i}", "platform": platform, "title": f"Rick Owens geobasket {i}", "title_en": f"Rick Owens geobasket {i}",
           "price": 300.0 + i, "url": url, "image": "", "first_seen": now, "last_seen": seen or now, "ok": 1, "score": score, "comp": 1,
           "math": MATH, "reasons": "[]", "verdict": "Verified Lead", "auth_score": 90, "ends_at": ends,
           "auction": json.dumps({"ends_at": ends, "bid": 100, "bids": 2, "low": 1, "high": 2}) if ends else None, **kw}
    with db.conn() as c:
        c.execute(f"INSERT INTO listings({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))


def watch():
    wid = db.save_watch({"name": "Geobasket", "sources": {}, "query": "geobasket"})
    with db.conn() as c:
        c.execute("UPDATE watches SET last_scan=? WHERE id=?", (time.time(), wid))
    return wid


def ld(avail, extra=""):
    return ('<script type="application/ld+json">{"@type":"BreadcrumbList"}</script><script data-x="1" type="application/ld+json">'
            + json.dumps({"@type": "Product", "offers": {"@type": "Offer", "availability": avail}}) + "</script>" + extra)


def yahoo(status):
    return ('<script id="__NEXT_DATA__" type="application/json">' + json.dumps(
        {"props": {"pageProps": {"initialState": {"item": {"detail": {"item": {"status": status}}}}}}}) + "</script>")


# ------------------------------------------------------------------ reading item pages
@pytest.mark.parametrize("platform,body,want", [
    ("Grailed", ld("https://schema.org/InStock"), "live"), ("Grailed", ld("https://schema.org/SoldOut"), "sold"),
    ("Poshmark", ld("https://schema.org/OutOfStock"), "sold"), ("TreFac Style", ld("https://schema.org/InStock"), "live"),
    ("Bunjang", ld("https://schema.org/InStock", "Sold out sold_out"), "live"),          # its page text always says "Sold out"
    ("Rakuma", ld("http://schema.org/InStock", "soldout"), "live"),
    ("Rakuma", ld("http://schema.org/InStock", '<div class="soldout-section">'), "sold"),  # schema.org data stays InStock
    ("Yahoo JP", yahoo("open"), "live"), ("Yahoo JP", yahoo("closed"), "ended"), ("Yahoo JP", "<html>", None),
    ("Kindal", '{"available":true}', "live"), ("VSP", '{"available":false}', "sold"), ("VSP", "<html>", None),
    ("Grailed", "<html>a list page</html>", None)])
def test_parse(platform, body, want):
    assert av.parse(platform, body) == want


def test_only_item_pages_of_known_marketplaces_are_checked():
    assert av.platform_of(GR % 5) == "Grailed" and av.platform_of(SHOP % 5) == "2nd Street USA"
    for u in ("https://www.grailed.com/listings/5/edit", "https://evil.com/?https://www.grailed.com/listings/5", "http://localhost/", "", None,
              GR % 5 + "\n"):
        assert av.platform_of(u) is None


def test_fetch_status_http(monkeypatch):
    def boom(code):
        def get(url, **kw):
            raise urllib.error.HTTPError(url, code, "x", {}, None)
        return get
    monkeypatch.setattr(av, "get", boom(404))
    assert av.fetch_status(GR % 1) == "removed" and av.fetch_status(YJ % 12345) == "ended"
    monkeypatch.setattr(av, "get", boom(503))
    assert av.fetch_status(GR % 1) is None                    # an outage never hides anything
    seen = []
    monkeypatch.setattr(av, "get", lambda url, **kw: seen.append(url) or b'{"available":false}')
    assert av.fetch_status(SHOP % 1) == "sold" and seen == [SHOP % 1 + ".js"]


def test_rakuma_search_skips_the_sold_out_ribbon():
    html = open(os.path.join(os.path.dirname(__file__), "fixtures", "rakuma_rick.html"), encoding="utf-8").read()
    n = len(sources.parse_rakuma(html, 0.0064))
    one = html.replace('<div class="item-box__icon-section">', '<div class="item-box__soldout_ribbon">SOLD OUT</div>\n<div class="item-box__icon-section">', 1)
    assert one != html and len(sources.parse_rakuma(one, 0.0064)) == n - 1


# ------------------------------------------------------------------ every surface
def test_gone_listings_leave_every_surface(web):
    wid, now = watch(), time.time()
    add(wid, 1, GR % 1)
    add(wid, 2, GR % 2)
    add(wid, 3, YJ % 33333, "Yahoo JP", ends=now - 5)
    add(wid, 4, YJ % 44444, "Yahoo JP", ends=now + 3600)
    av.record(GR % 2, "sold")
    left = {GR % 1, YJ % 44444}
    assert {d["url"] for d in scan.top_deals()} == left
    assert {d["url"] for d in web.get("/feed.json").get_json()["deals"]} == left
    assert {d["url"] for d in web.get("/feed.json?q=geobasket").get_json()["deals"]} == left
    assert {r["url"] for r in search.text_indexed("geobasket")} == left
    r = web.post("/api/search", json={"hint": "geobasket"}).get_json()
    assert {x["url"] for x in r["results"]} == left
    for page in ("/", f"/watch/{wid}", "/?auction=1&sort=ends"):
        h = web.get(page).get_data(as_text=True)
        assert GR % 2 not in h and YJ % 33333 not in h and YJ % 44444 in h
    with db.conn() as c:                                       # flagged tab too
        c.execute("UPDATE listings SET verdict='Quarantined: Likely Fake'")
    h = web.get(f"/watch/{wid}?tab=flagged").get_data(as_text=True)
    assert GR % 1 in h and GR % 2 not in h and YJ % 33333 not in h
    suggest._cache.update(v=None)
    assert suggest.live_counts().get("Rick Owens") == 2
    assert [r["url"] for r in av.drop_gone([{"url": GR % 1}, {"url": GR % 2}, {"url": "u"}])] == [GR % 1, "u"]


def test_photo_index_skips_gone(web):
    wid = watch()
    for i in (1, 2):
        add(wid, i, GR % i, image=f"https://i/{i}.jpg")
        with db.conn() as c:
            c.execute("INSERT INTO images(url) VALUES(?)", (f"https://i/{i}.jpg",))
    av.record(GR % 2, "removed")
    assert [r["url"] for r in search.indexed_candidates()] == [GR % 1]


def test_sold_price_stays_a_comp_and_deal_page_says_sold(web):
    wid = watch()
    add(wid, 1, GR % 1)
    assert "gonenote\"" not in web.get(f"/deal/{wid}/x-1").get_data(as_text=True)
    assert list(av._want) == [GR % 1]                          # opening it asks for a fresh check
    av.record(GR % 1, "sold")
    assert "This item has sold." in web.get(f"/deal/{wid}/x-1").get_data(as_text=True)
    with db.conn() as c:
        assert len(db.comp_rows(c, wid)) == 1


def test_scan_does_not_resurrect_a_sold_item_but_a_live_check_does(web, monkeypatch):
    wid = watch()
    l = {"platform": "2nd Street USA", "id": "2nd-1", "title": "Rick Owens geobasket", "price": 300.0, "shipping": None, "currency": "USD",
         "condition": "Used", "url": SHOP % 1, "image": "", "seller": "s", "location": "US", "listed_at": "", "size": "", "extra": ""}
    run = lambda: scan.run_watch(db.get_watch(wid), send_alerts=False, listings=[dict(l)], analyse_images=False)
    gone = lambda: scan_row(wid)["gone"]
    run()
    av.record(SHOP % 1, "sold")
    run()
    assert gone() == "sold"                                    # its search page lists sold items without saying so
    monkeypatch.setattr(av, "fetch_status", lambda url: "live")
    assert av.check(SHOP % 1) == "live" and gone() is None


def scan_row(wid):
    with db.conn() as c:
        return c.execute("SELECT * FROM listings WHERE watch_id=?", (wid,)).fetchone()


def test_scan_stores_auction_end_and_old_rows_are_backfilled(web):
    wid, ends = watch(), time.time() + 500
    add(wid, 1, YJ % 11111, "Yahoo JP", ends=ends)
    with db.conn() as c:
        c.execute("UPDATE listings SET ends_at=NULL")
    db.init()
    assert scan_row(wid)["ends_at"] == ends


def test_no_alert_for_an_item_that_already_sold(web, monkeypatch):
    wid = watch()
    add(wid, 9, GR % 9)                                        # not the first scan
    items = [{"platform": "Grailed", "id": f"grailed-{i}", "title": "Rick Owens geobasket", "price": 100.0 + i, "shipping": 0.0, "currency": "USD",
              "condition": "Used", "url": GR % i, "image": "", "seller": "s", "location": "", "listed_at": "", "size": "", "extra": ""} for i in (1, 2)]
    sent = []
    monkeypatch.setattr(scan, "fetch_all", lambda w: (items, {}))
    monkeypatch.setattr(scan.scoring, "is_alert", lambda m, w: True)
    monkeypatch.setattr(scan.scoring, "score", lambda *a: {"market": 500.0, "score": 80.0, "confidence": 1.0})
    monkeypatch.setattr(scan.alerts, "send", lambda w, l, m, v: sent.append(l["url"]) or [])
    monkeypatch.setattr(av, "fetch_status", lambda url: "sold" if url == GR % 1 else "live")
    scan.run_watch(db.get_watch(wid), analyse_images=False)
    assert sent == [GR % 2]


# ------------------------------------------------------------------ the sweep
def test_due_order_and_freshness(web):
    wid, now = watch(), time.time()
    add(wid, 1, GR % 1)                                        # in a scan just now, and Grailed leaves sold items out
    add(wid, 2, SHOP % 2, "2nd Street USA", score=10)          # in the feed; its search page can't prove it is unsold
    add(wid, 3, SHOP % 3, "2nd Street USA", score=90)
    add(wid, 4, GR % 4, seen=now - 3 * 86400)                  # only Image Search still finds it
    add(wid, 5, "https://www.vestiairecollective.com/x", "Vestiaire")
    add(wid, 6, YJ % 66666, "Yahoo JP", ends=now - 9, seen=now - 3 * 86400)
    assert av.due(now=now) == [(SHOP % 3, True), (SHOP % 2, True), (GR % 4, False)]
    av.record(SHOP % 3, "live"); av.record(GR % 4, None)
    assert av.due(now=now + 5) == [(SHOP % 2, True)]
    av.record(SHOP % 2, "sold")
    assert av.due(now=now + 5) == []
    with db.conn() as c:                                       # a scan still returns it half a day later: relisted?
        c.execute("UPDATE listings SET last_seen=? WHERE url=?", (now + 13 * 3600, SHOP % 2))
    assert (SHOP % 2, True) in av.due(now=now + 13 * 3600)


def test_refusal_pauses_that_marketplace_and_hides_nothing(web, monkeypatch):
    wid, calls = watch(), []
    for i in (1, 2):
        add(wid, i, SHOP % i, "2nd Street USA")
    def refuse(url):
        calls.append(url)
        raise Blocked("HTTP 403")
    monkeypatch.setattr(av, "fetch_status", refuse)
    assert av.check(SHOP % 1) is None and av.check(SHOP % 2) is None and len(calls) == 1
    assert av.due() == [] and len(scan.top_deals()) == 2 and av.stats()["paused"] == ["2nd Street USA"]


def test_broken_links_do_not_empty_the_feed(web, monkeypatch):
    wid = watch()
    for i in range(30):
        add(wid, i, SHOP % i, "2nd Street USA")
    monkeypatch.setattr(av, "fetch_status", lambda url: "removed")
    for url, fresh in av.due():
        av.check(url, fresh)
    assert len(scan.top_deals()) == 30 - av.MAX_404


def test_loop_takes_visitor_requests_first(web, monkeypatch):
    wid, order = watch(), []
    add(wid, 1, SHOP % 1, "2nd Street USA")
    av.want(GR % 7)
    monkeypatch.setattr(av, "check", lambda url, fresh=False: order.append(url))

    class Stop(BaseException):
        pass

    def sleep(s):
        if len(order) == 2:
            raise Stop
    with pytest.raises(Stop):
        av.loop(sleep=sleep)
    assert order == [GR % 7, SHOP % 1]


# ------------------------------------------------------------------ Saved
def test_saved_status_api(web):
    wid, now = watch(), time.time()
    add(wid, 1, GR % 1)
    add(wid, 2, YJ % 22222, "Yahoo JP", ends=now - 5)
    av.record(GR % 1, "sold")
    av.record(GR % 8, "removed")                               # saved from a live search: in no watch
    j = web.post("/api/listing_status", json={"urls": [GR % 1, YJ % 22222, GR % 8, GR % 9, "https://evil.com/", 5]}).get_json()
    assert j == {"gone": {GR % 1: "Sold", YJ % 22222: "Ended", GR % 8: "No longer listed"}, "pending": 1, "checker": av.checker()}
    assert list(av._want) == [GR % 9]
    for bad in ([], {"urls": "x"}, {"urls": None}):
        assert web.post("/api/listing_status", json=bad).get_json()["gone"] == {}
    h = web.get("/saved").get_data(as_text=True)
    assert "/api/listing_status" in h and "sv-dead" in h


def test_high_memory_slows_the_checks_but_does_not_stop_them(web, monkeypatch):
    monkeypatch.setattr(av.memory, "trim", lambda: 400)
    assert av._room(lambda: False) == (True, 4) and av._room(lambda: True) == (True, 15)
    monkeypatch.setattr(av.memory, "trim", lambda: 480)
    assert av._room(lambda: True)[0] is False


def test_feed_item_missing_from_the_newest_scan_is_checked_at_once(web):
    wid, now = watch(), time.time()
    add(wid, 1, GR % 1)
    add(wid, 2, GR % 2, seen=now - 1200)
    assert av.due() == [(GR % 2, True)]
    av.record(GR % 2, "live")
    assert av.due() == []


def test_checker_says_where_it_is_stuck(monkeypatch):
    import threading
    stop = threading.Event()

    def stuck_here():
        stop.wait(10)
    t = threading.Thread(target=stuck_here, daemon=True)
    t.start()
    monkeypatch.setattr(av, "STATE", {"s": "choosing what to check", "at": time.time() - 90, "thread": t})
    assert av.checker().startswith("choosing what to check for 90s in ") and "stuck_here" in av.checker()
    stop.set()
    t.join()
    assert "thread stopped" in av.checker()
