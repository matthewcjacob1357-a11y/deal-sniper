"""Live Yahoo! Auctions Japan auctions: end time / bids captured, estimated final price, the estimate flowing into
landed cost + flip math, the 'Ending soon' sort and 'Live auctions only' filter on every listing surface, and the
RFC 9309 robots.txt matcher that makes the closed-auction comps fetch allowed. No network."""
import datetime, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

from dealsniper import alerts, auctions, facets, fetch, scan, scoring, shipping, sorting, sources

FX = os.path.join(os.path.dirname(__file__), "fixtures")
RATE = 0.0064
FIXTURE_NOW = 1796922324          # when yahoojp_geobasket.html was captured (pvImpUnixtime)
WATCH = {"id": 1, "name": "Rick Owens Geobasket", "must_include": "geobasket|ジオバスケット", "exclude": "",
         "niche": "footwear", "sources": {"yahoojp": {"query": "リックオウエンス ジオバスケット"}}}


def fx(name):
    return open(os.path.join(FX, name), encoding="utf-8", errors="ignore").read()


def live_items():
    return sources.parse_yahoojp(fx("yahoojp_geobasket.html"), RATE)


def closed_items():
    return sources.parse_yahoojp_closed(fx("yahoojp_closed_geobasket.html"), RATE)


# ------------------------------------------------------------------ robots.txt (RFC 9309)
YAHOO_ROBOTS = """User-agent: *
Disallow: /closedsearch/
Disallow: /closedsearch
Disallow: /search/*?*s1=
Disallow: /search/*?*o1=
Disallow: /closedsearch/*?*n=
Disallow: /jp/show/
Allow: /closedsearch/closedsearch
Allow: /jp/show/description
"""


def test_robots_longest_match_and_wildcards():
    r = fetch.Robots(YAHOO_ROBOTS)
    ok = lambda p: r.can_fetch(fetch.UA, "https://auctions.yahoo.co.jp" + p)
    assert ok("/closedsearch/closedsearch?p=geobasket")          # Allow is longer than Disallow: /closedsearch/
    assert not ok("/closedsearch/other")
    assert ok("/search/search?p=geobasket")
    assert not ok("/search/search?p=geobasket&s1=new&o1=d")       # the scraper's old sort params
    assert ok("/jp/show/description?aID=1") and not ok("/jp/show/qanda")
    assert ok("/")


def test_robots_dollar_groups_and_fallbacks():
    r = fetch.Robots("User-agent: Googlebot\nDisallow: /\n\nUser-agent: *\nDisallow: /search/\nAllow: /search/$\n")
    assert r.can_fetch(fetch.UA, "https://fril.jp/search/") and not r.can_fetch(fetch.UA, "https://fril.jp/search/x")
    assert r.can_fetch(fetch.UA, "https://fril.jp/s?query=a")      # the Googlebot group is not ours
    mine = fetch.Robots("User-agent: *\nDisallow: /\n\nUser-agent: DealSniper\nAllow: /\n")
    assert mine.can_fetch("DealSniper/0.1 (+x)", "https://e.com/a")
    assert fetch.Robots("").can_fetch(fetch.UA, "https://e.com/a")
    assert not fetch.Robots(disallow_all=True).can_fetch(fetch.UA, "https://e.com/")


def test_yahoojp_search_url_has_no_disallowed_params(monkeypatch):
    seen = []
    monkeypatch.setattr(sources, "get", lambda url, **k: seen.append((url, k)) or b"<html></html>")
    monkeypatch.setattr(sources, "jpy_usd", lambda: RATE)
    sources.yahoojp({"query": "ジオバスケット"}, "")
    sources.yahoojp_closed("ジオバスケット")
    assert "s1=" not in seen[0][0] and "o1=" not in seen[0][0] and seen[0][0].startswith("https://auctions.yahoo.co.jp/search/search?p=")
    assert seen[1][0].startswith("https://auctions.yahoo.co.jp/closedsearch/closedsearch?p=") and seen[1][1]["ttl"] >= 3600
    r = fetch.Robots(YAHOO_ROBOTS)
    assert all(r.can_fetch(fetch.UA, u) for u, _ in seen)


# ------------------------------------------------------------------ scraper
def test_parse_yahoojp_captures_auctions():
    items = live_items()
    auc = [l for l in items if l["auction"]]
    fixed = [l for l in items if not l["auction"]]
    assert len(items) == 50 and len(auc) == 4 and fixed
    q = next(l for l in auc if l["id"] == "yj-q1253849529")
    a = q["auction"]
    assert a["bid"] == round(150000 * RATE, 2) and a["bid_jpy"] == 150000 and a["bids"] == 0 and a["watchers"] >= 0
    assert a["ends_at"] == datetime.datetime(2026, 12, 13, 12, 53, 13, tzinfo=datetime.timezone.utc).timestamp()   # 21:53:13 JST
    assert a["buy_now"] is None
    assert q["price"] == a["bid"] and "current bid" in q["extra"]
    t = next(l for l in auc if l["id"] == "yj-t1245147236")
    assert t["auction"]["buy_now"] == round(270000 * RATE, 2) and t["price"] == round(260000 * RATE, 2)
    assert all(l["auction"] is None for l in fixed) and fixed[0]["price"] == round(29800 * RATE, 2)


def test_parse_yahoojp_closed():
    c = closed_items()
    assert len(c) == 13
    jumbo = next(x for x in c if x["price"] == round(144100 * RATE, 2))
    assert jumbo["auction"] and jumbo["bids"] == 37 and jumbo["ended_at"]
    assert not next(x for x in c if x["price"] == round(87000 * RATE, 2))["auction"]          # sold at a fixed price
    assert not next(x for x in c if x["price"] == round(170000 * RATE, 2))["auction"]         # one bid = no competition


# ------------------------------------------------------------------ estimate
def A(bid=100.0, bids=5, watchers=10, hours=24, buy_now=None, now=1_000_000.0):
    return {"bid": bid, "bids": bids, "watchers": watchers, "ends_at": now + hours * 3600, "buy_now": buy_now}


def test_estimate_momentum_shape():
    now = 1_000_000.0
    e = lambda **k: auctions.estimate(A(**k), now)["est"]
    assert e(bids=0, watchers=0) == 100.0                                       # no interest: ends at the start price
    assert e(bids=0, watchers=20) > 100.0
    assert e(bids=1) < e(bids=5) < e(bids=40)                                   # more bidding -> higher
    assert e(hours=0.5) < e(hours=24) < e(hours=72)                             # more time -> more room to climb
    assert e(hours=0.5) > 100.0                                                 # closing-minute sniping is real
    assert e(bids=500, watchers=500, hours=200) <= 250.0                        # bounded
    assert e(bids=40, buy_now=120.0) == 120.0                                   # buy-now caps it
    x = auctions.estimate(A(), now)
    assert x["low"] <= x["est"] <= x["high"] and x["low"] >= 100.0 and not x["ended"] and x["secs_left"] == 86400
    assert "5 bids" in x["basis"] and "10 watching" in x["basis"] and "1d 0h left" in x["basis"]


def test_estimate_ended_and_comps():
    now = 1_000_000.0
    ended = auctions.estimate(A(hours=-1), now)
    assert ended["ended"] and ended["est"] == 100.0 and ended["secs_left"] == 0
    plain = auctions.estimate(A(bid=10, bids=3, watchers=10, hours=48), now)["est"]
    comps = [150, 160, 170, 180, 400]
    pulled = auctions.estimate(A(bid=10, bids=3, watchers=10, hours=48), now, comps, "auction")
    assert plain < pulled["est"] < 170 and pulled["n_comps"] == 5 and "5 closed auctions median" in pulled["basis"]
    late = auctions.estimate(A(bid=10, bids=3, watchers=10, hours=0.2), now, comps, "auction")["est"]
    assert plain < late < pulled["est"]                                         # less time left, less pull
    high = auctions.estimate(A(bid=300, bids=10, hours=10), now, comps, "auction")["est"]
    assert high == auctions.estimate(A(bid=300, bids=10, hours=10), now)["est"]  # comps never pull an estimate down
    capped = auctions.estimate(A(bid=10, bids=3, hours=48, buy_now=60), now, comps, "auction")
    assert capped["est"] == 60 and capped["high"] == 60


def test_comp_prices_use_watch_filter_and_prefer_auctions():
    now = FIXTURE_NOW
    comps, kind = auctions.comp_prices(closed_items(), WATCH, now)
    assert kind == "auction" and sorted(comps) == pytest.approx([x * RATE for x in (85676, 117000, 124300, 125100, 144100)], abs=0.01)
    assert auctions.comp_prices(closed_items(), WATCH, now + 400 * 86400) == ([], "")    # too old
    few = [c for c in closed_items() if not c["auction"]]
    comps, kind = auctions.comp_prices(few, WATCH, now)
    assert kind == "sold" and all(round(c / RATE) not in (9500, 7400, 6401) for c in comps)   # 似/風 lookalikes dropped


def test_apply_sets_price_to_estimate_and_keeps_bid():
    items = live_items()
    auctions.apply(items, [500, 600, 700], "auction", FIXTURE_NOW)
    for l in items:
        a = l["auction"]
        if a:
            assert l["price"] == a["est"] >= a["bid"] and a["basis"] and a["estimated_at"] == FIXTURE_NOW
    before = {l["id"]: l["price"] for l in items}
    auctions.apply(items, [500, 600, 700], "auction", FIXTURE_NOW)                     # idempotent: bid kept
    assert {l["id"]: l["price"] for l in items} == before


# ------------------------------------------------------------------ flip math + landed cost
def test_estimate_drives_landed_cost_and_flip_math():
    l = {"platform": "Yahoo JP", "title": "Rick Owens geobasket", "price": 400.0, "shipping": None, "import": True,
         "condition": "Used", "auction": {"bid": 100.0, "bids": 20, "watchers": 30, "ends_at": time.time() + 7200}}
    auctions.apply([l], [450, 500, 520], "auction")
    assert l["price"] > 100
    base = {"n": 12, "median": 900.0, "spread": 0.1}
    m = scoring.score(l, base, {"resell_platform": "grailed"})
    q = shipping.quote(l, "US")
    assert m["cost"] == pytest.approx(l["price"] + m["import_cost"], abs=0.02)     # bought at the estimate, not the bid
    assert m["discount"] == pytest.approx(1 - l["price"] / 900, abs=0.001)
    assert q["duty"] == shipping.quote({**l, "price": l["price"]}, "US")["duty"]
    bid_only = shipping.quote({**l, "price": 100.0}, "US")
    assert q["total"] >= bid_only["total"]                                           # duty on the estimated value
    fixed = {**l, "auction": None}
    assert scoring.score(l, base, {})["confidence"] < scoring.score(fixed, base, {})["confidence"]   # an estimate is less sure


# ------------------------------------------------------------------ sorting
def test_sort_ending_soon_puts_non_auctions_and_ended_last():
    now = time.time()
    rows = [{"id": "fixed", "price": 10, "auction": None},
            {"id": "late", "price": 10, "auction": {"ends_at": now + 9000}},
            {"id": "ended", "price": 10, "auction": {"ends_at": now - 60}},
            {"id": "soon", "price": 10, "auction": {"ends_at": now + 600}}]
    assert [r["id"] for r in sorting.sort_rows(rows, "ends", "asc")][:2] == ["soon", "late"]
    assert [r["id"] for r in sorting.sort_rows(rows, "ends", "desc")][:2] == ["late", "soon"]
    assert sorting.parse({"sort": "ends"}) == ("ends", "asc") and sorting.parse({"sort": "ending_soon"}) == ("ends", "asc")
    assert [r["id"] for r in sorting.sort_search(rows, "ends", "asc")][:2] == ["soon", "late"]
    assert sorting.parse_search({"sort": "ending"}) == ("ends", "asc")


def test_auction_filter():
    now = time.time()
    f = facets.parse_args({"auction": "1"})
    assert f["auction"] and facets.active(f) and ("auction", "1") in facets.carry(f)
    assert facets.row_ok({"title": "x", "price": 1, "auction": {"ends_at": now + 60}}, f)
    assert not facets.row_ok({"title": "x", "price": 1, "auction": {"ends_at": now - 60}}, f)
    assert not facets.row_ok({"title": "x", "price": 1, "auction": None}, f)
    assert not facets.parse_args({})["auction"]


def test_alert_names_estimate_and_bid():
    l = {"title": "Rick", "url": "u", "price": 300.0, "platform": "Yahoo JP",
         "auction": {"bid": 120.0, "bids": 7, "ends_at": time.time() + 3 * 3600 + 120}}
    m = {"market": 600, "discount": 0.5, "net_profit": 100, "roi": 0.3, "confidence": 0.7, "score": 60, "sell_on": "grailed"}
    d = alerts.discord_payload({"name": "W"}, l, m)["embeds"][0]["description"]
    assert "~$300** est. final (bid $120, 7 bids, ends in 3h" in d
    assert alerts.discord_payload({"name": "W"}, {**l, "auction": None}, m)["embeds"][0]["description"].startswith("**$300**")


# ------------------------------------------------------------------ scan + every listing surface
@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "a.db"))
    db._local.c = None
    import importlib, app as appmod
    importlib.reload(appmod)
    wid = db.save_watch({"name": "Geobasket JP", "niche": "footwear", "query": "geobasket",
                         "must_include": "geobasket|ジオバスケット", "exclude": "", "resell_platform": "grailed",
                         "sources": {"yahoojp": {"query": "リックオウエンス ジオバスケット"}}, "enabled": 1,
                         "min_discount": 0.2, "min_profit": 25, "min_confidence": 0.1, "ask_to_sale": 0.85,
                         "market_override": 1500})
    now = time.time()
    items = live_items()
    shift = now - FIXTURE_NOW          # keep the fixture's auctions live, relative to the real clock
    for l in items:
        if l["auction"]:
            l["auction"]["ends_at"] += shift
    res = scan.run_watch(db.get_watch(wid), send_alerts=False, listings=items, now=now, analyse_images=False,
                         closed=closed_items())
    appmod.app.config["TESTING"] = True
    yield appmod.app.test_client(), db, wid, res
    db._local.c = None


def test_scan_stores_auction_and_scores_on_estimate(app_client):
    c, db, wid, res = app_client
    assert "4 live, 5 closed comps (auction)" == res["status"]["auctions"]
    with db.conn() as cx:
        r = cx.execute("SELECT * FROM listings WHERE watch_id=? AND id='yj-q1253849529'", (wid,)).fetchone()
    a = json.loads(r["auction"])
    assert r["price"] == a["est"] > a["bid"] and a["n_comps"] == 5
    m = json.loads(r["math"] or "{}")
    if m.get("market"):
        assert m["cost"] >= r["price"]


def test_feed_json_and_ending_soon_view(app_client):
    c, db, wid, _ = app_client
    j = c.get("/feed.json?watch=%d&sort=ends&limit=100" % wid).get_json()
    assert j["sort"] == "ends" and j["dir"] == "asc"
    lefts = [d["auction"]["secs_left"] for d in j["deals"] if d["auction"]]
    assert lefts and lefts == sorted(lefts)
    assert all(d["auction"] for d in j["deals"][:len(lefts)])                        # auctions first, soonest first
    a = j["deals"][0]["auction"]
    assert {"bid", "bids", "watchers", "ends_at", "est", "low", "high", "basis", "secs_left", "left"} <= set(a)
    only = c.get("/feed.json?watch=%d&auction=1" % wid).get_json()
    assert only["filters"]["auction"] is True and len(only["deals"]) == len(lefts)
    r = c.get("/ending-soon?gender=mens")
    assert r.status_code == 302 and "auction=1" in r.location and "sort=ends" in r.location and "gender=mens" in r.location


@pytest.mark.parametrize("view", ["gallery", "table"])
@pytest.mark.parametrize("path", ["/", "/watch/{wid}", "/watch/{wid}?tab=flagged"])
def test_html_surfaces_show_estimate_time_left_and_sort(app_client, view, path):
    c, db, wid, _ = app_client
    url = path.format(wid=wid)
    h = c.get(url + ("&" if "?" in url else "?") + f"view={view}&sort=ends&auction=1").get_data(as_text=True)
    assert "sort=ends" in h and "Live auctions only" in h and 'name="auction"' in h
    if "flagged" not in url:
        assert "est. final" in h and "ends in" in h and 'data-ends="' in h and 'class="auc"' in h
        assert h.count("est. final") >= 2                                            # table + gallery both render it
    assert "Ending soon" in h                                                         # nav link + sort bar


def test_nav_and_saved_page(app_client):
    c, *_ = app_client
    h = c.get("/saved").get_data(as_text=True)
    assert 'id="sv-sort"' in h and 'value="ends"' in h and 'id="sv-auc"' in h and "est. final" in h
    base = c.get("/").get_data(as_text=True)
    assert "auc:l.auc||null" in base and "function tick()" in base and 'href="/ending-soon"' in base


def test_ldata_carries_auction(app_client):
    import app as appmod
    d = json.loads(appmod.ldata({"url": "u", "title": "t", "price": 300.0, "platform": "Yahoo JP",
                                 "auction": {"ends_at": 2e9, "bid": 100.0, "bids": 3, "low": 250, "high": 360}}))
    assert d["auc"]["ends_at"] == 2e9 and d["auc"]["bid"] == 100.0 and d["price"] == 300.0
    assert "auc" not in json.loads(appmod.ldata({"url": "u", "title": "t", "price": 1, "platform": "Grailed"}))


def test_search_card_and_row_partials_render_auction(app_client):
    import app as appmod
    from flask import render_template_string
    now = time.time()
    r = {"url": "https://auctions.yahoo.co.jp/jp/auction/x1", "title": "Rick Owens ジオバスケット", "price": 640.0,
         "platform": "Yahoo JP", "image": "", "sim": 0.8, "auth_score": None, "gender": "mens", "size_attr": "",
         "verdict": "Live · not yet assessed", "reasons": [], "live": True, "condition": "Used",
         "auction": {"ends_at": now + 5400, "bid": 500.0, "bids": 9, "watchers": 12, "low": 560, "high": 760,
                     "basis": "bid $500 · 9 bids"}}
    auctions.annotate([r], now)
    with appmod.app.test_request_context("/search"):
        h = render_template_string('{% set kind = "search" %}{% set idx = 0 %}{% include "_card.html" %}', r=r)
        cell = render_template_string('{% include "_price.html" %}|{% include "_ends.html" %}', r=r)
    assert 'data-endsat="%d"' % int(now + 5400) in h and 'data-auc="1"' in h and "~$640" in h
    assert "bid $500" in cell and "9 bids" in cell and "ends in 1h 30m" in cell and "soon" in cell and "JST" in cell
    ended = dict(r, auction=dict(r["auction"], ends_at=now - 5))
    auctions.annotate([ended], now)
    with appmod.app.test_request_context("/search"):
        assert "ended" in render_template_string('{% include "_ends.html" %}', r=ended)
        assert render_template_string('{% include "_price.html" %}', r={"price": 99.0}) == "$99"
