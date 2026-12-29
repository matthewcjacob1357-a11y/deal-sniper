"""Shopify shops (Kindal, Archive Reloaded, Marrkt) through one reusable connector, and TreFac Style (JP):
saved-page parsers, sold-out handling, landed cost, watch + search wiring. No network."""
import json
import os
import urllib.parse

import pytest

from dealsniper import facets, scoring, search, seeds, shipping, sources
from dealsniper.fetch import UA, Blocked, Robots

FX = os.path.join(os.path.dirname(__file__), "fixtures")
NEW = ("kindal", "archivereloaded", "marrkt", "trefac")


def fx(name):
    with open(os.path.join(FX, name), encoding="utf-8") as f:
        return f.read()


@pytest.fixture(autouse=True)
def tmpdb(tmp_path, monkeypatch):
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    for cur, rate in (("JPY", "0.0065"), ("GBP", "1.25")):
        monkeypatch.setenv(f"DS_{cur}_USD", rate)
    db._local.c = None
    db.init()
    yield db
    db._local.c = None


# ------------------------------------------------------------------ Shopify shops
def test_kindal_page():
    items = sources.parse_shop("kindal", fx("kindal_rick.html"))
    assert len(items) == 8
    a = items[0]
    assert a["platform"] == "Kindal" and a["id"] == "kindal-8193814790195"
    assert a["title"].startswith("RICK OWENS") and "ワイドパンツ" in a["title"]
    assert a["price"] == pytest.approx(99660 * 0.0065, abs=0.01) and a["currency"] == "USD"
    assert a["url"] == "https://shop.kind.co.jp/products/8001001220222"
    assert a["image"] == "https://shop.kind.co.jp/cdn/shop/files/8001001220222_1.jpg?v=1798374060&width=400"
    assert a["import"] is True and a["comp"] is False and a["landed"] == "jp"
    assert facets.infer_gender(a) == "mens" and a["listed_at"].startswith("2026-12-27")


def test_sold_out_products_are_dropped():
    page = fx("kindal_rick.html")
    sold = page.replace('"available": true', '"available": false', 1)
    assert sold != page
    ids = [l["id"] for l in sources.parse_shop("kindal", sold)]
    assert len(ids) == 7 and "kindal-8193814790195" not in ids


def test_archive_reloaded_is_domestic_with_free_shipping_but_never_a_comp():
    items = sources.parse_shop("archivereloaded", fx("archivereloaded_rick.html"))
    assert len(items) == 8 and all(l["image"].startswith("https://archivereloaded.com/cdn/shop/") for l in items)
    l = items[1]
    assert l["title"] == "Rick Owens Turbo Cyclops Megalace Boots" and l["price"] == 2000.0
    assert l["size"] == "43, 44"                      # every size variant, not just the first
    assert l["shipping"] == 0.0 and l["comp"] is False and not l.get("import")
    assert scoring.landed_cost(l, {}) == 0


def test_marrkt_sizes_and_gbp():
    items = sources.parse_shop("marrkt", fx("marrkt_stone.html"))
    l = items[0]
    assert l["title"] == "Stone Island Brushed Cotton Canvas Zip Overshirt" and l["size"] == "L"
    assert l["price"] == pytest.approx(187.5) and l["landed"] == "marrkt" and l["comp"] is False
    assert facets.size_match(l, "L") is True and facets.size_match(l, "S") is False


def test_shop_page_without_search_event_still_parses():
    page = fx("marrkt_stone.html").replace('"events":', '"other":')
    items = sources.parse_shop("marrkt", page)
    assert len(items) == 8 and items[0]["image"] == ""


def test_shop_fetch_url_brand_filter_and_robots(monkeypatch):
    seen = []
    monkeypatch.setattr(sources, "get", lambda url, **k: seen.append(url) or fx("marrkt_stone.html").encode())
    assert len(sources.SOURCES["marrkt"]({"query": "stone island", "brand": "stone ?island"}, "", timeout=5)) == 8
    assert sources.SOURCES["marrkt"]({"query": "stone island", "brand": "prada"}, "") == []
    u = urllib.parse.urlsplit(seen[0])
    assert u.netloc == "www.marrkt.com" and u.path == "/search" and urllib.parse.parse_qs(u.query)["q"] == ["stone island"]
    rules = Robots("User-agent: *\nAllow: /\nDisallow: /collections/*sort_by*\n")   # what every shop here publishes
    assert rules.can_fetch(UA, seen[0])


# ------------------------------------------------------------------ TreFac Style
def test_trefac_page():
    items = sources.parse_trefac(fx("trefac_rick.html"), 0.0065)
    assert len(items) == 5
    a, b, c, d = items[:4]
    assert a["platform"] == "TreFac Style" and a["id"] == "trefac-4645350" and a["price"] == 143.0
    assert a["url"] == "https://www.trefac.jp/store/1004020244313004/c4645350/"
    assert a["image"] == "https://www.trefac.jp/image/item/1004020244313004/w400/1004020244313004_01_3168w.jpeg"
    assert a["title"].startswith("Rick Owens リックオウエンス 2020年 TECUATL") and "古着" not in a["title"]
    assert a["size"] == "46" and facets.infer_gender(a) == "mens"
    assert b["title"].startswith("RICK OWENS HOODED TUNIC") and facets.infer_gender(b) == "womens"   # brand added when missing
    assert c["size"] == "" and d["size"] == "L"       # "check the measurements" is not a size; "SIZE L" is L
    assert all(l["import"] is True and l["comp"] is False and l["landed"] == "jp" for l in items)
    assert sources.parse_trefac("", 0.0065) == []


def test_trefac_reads_the_items_whose_photo_loads_later():
    """Only the first 12 of the 90 items on a page have a plain <img src>; the rest are lazy-loaded (data-src)."""
    l, = sources.parse_trefac(fx("trefac_lazy.html"), 0.0065)
    assert l["title"].startswith("DRKSHDW") and l["price"] == round(82500 * 0.0065, 2)
    assert l["image"] == "https://www.trefac.jp/image/item/3059002621932136/w400/3059002621932136_01_0215w.jpeg"


def test_trefac_fetch(monkeypatch):
    seen = []
    monkeypatch.setattr(sources, "get", lambda url, **k: seen.append(url) or fx("trefac_rick.html").encode())
    got = sources.SOURCES["trefac"]({"query": "リックオウエンス", "brand": "リックオウエンス"}, "")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(seen[0]).query)
    assert seen[0].startswith("https://www.trefac.jp/store/tcpsb/?") and q["srchword"] == ["リックオウエンス"] and q["order"] == ["new"]
    assert 0 < len(got) <= 5
    with pytest.raises(Blocked):
        sources.SOURCES["trefac"]({}, "")             # an empty search would return the whole shop


# ------------------------------------------------------------------ landed cost
def test_marrkt_route():
    l = {"platform": "Marrkt", "landed": "marrkt", "import": True, "price": 200, "shipping": None, "title": "jacket"}
    us = shipping.quote(l, "US", {"import_duty": 0.15})
    assert us["intl"] == pytest.approx(31.25) and us["duty"] == 0 and us["total"] == pytest.approx(31.25)   # GBP 25, duties covered
    gb = shipping.quote(l, "GB")
    assert gb["duty"] == gb["tax"] == 0 and gb["total"] == 0                                             # free over GBP 50
    assert shipping.quote({**l, "price": 20}, "GB")["total"] == pytest.approx(8.125, abs=0.01)
    assert shipping.quote(l, "DE")["tax"] > 0


def test_japanese_shops_use_the_japan_route():
    for p in ("Kindal", "TreFac Style"):
        q = shipping.quote({"platform": p, "price": 200, "shipping": None, "title": "jacket"}, "US")
        assert q["origin"] == "jp" and q["intl"] > 0 and q["duty"] > 0


# ------------------------------------------------------------------ wiring
def test_registered_everywhere():
    for k in NEW:
        assert k in sources.SOURCES and k in sources.FASHION_SOURCES and k in sources.LABELS
        assert sources.STATUS[k][0] == "live" and k in search._SRC_FN
    for p in ("Kindal", "Archive Reloaded", "Marrkt", "TreFac Style"):
        assert p in sources.REGION and p in scoring.PLATFORM_TRUST
    assert "mineandyours" not in sources.SOURCES and sources.STATUS["mineandyours"][0] == "blocked"


def test_live_search_plan_and_budget():
    p = search.plan_live({}, "Stone Island jacket")
    q = p["queries"]
    assert q["kindal"]["query"] == q["trefac"]["query"] == p["q_jp"]
    assert q["marrkt"]["query"] == q["archivereloaded"]["query"] == p["q_en"]
    assert all(q[k]["brand"] for k in NEW)
    assert not set(NEW) & set(search.plan_live({}, "Obscurebrandxyz jacket")["queries"])

    def run(name, params):
        return [{"platform": name, "id": f"{name}-{i}", "title": f"Stone Island jacket {i}", "price": 100 + i,
                 "url": f"https://x/{name}/{i}", "image": f"https://img/{name}/{i}.jpg", "condition": "Used", "extra": ""}
                for i in range(20)]
    seen = []
    plan = {**p, "queries": {**q, "ebay": q["vsp"], "ebay_intl": q["vsp"]}}   # the most sources that can ever run together
    cands, info = search.live_candidates(None, plan, run=run, feat=lambda u: seen.append(u) or search._NO_PHOTO, budget=5)
    assert len(plan["queries"]) == 13 and len(seen) == search.LIVE_MAX and {c["platform"] for c in cands} == set(plan["queries"])


def test_watch_form_adds_the_shops():
    import app as A
    src = A._sources_from_simple({"grailed_paths": "rick-owens/footwear", "poshmark_brand": "Rick_Owens",
                                  "query": "geobasket", "yahoojp_query": "リックオウエンス ジオバスケット"})
    assert set(NEW) <= set(src) and src["kindal"]["query"] == "リックオウエンス ジオバスケット"


def test_seed_migration_is_one_off_and_never_overwrites(tmpdb):
    old = {**seeds.SEEDS[1], "sources": {"yahoojp": {"query": "リックオウエンス ジオバスケット"}, "trefac": {"query": "mine"}}}
    wid = tmpdb.save_watch(old)
    tmpdb.set_setting("seeds_applied", json.dumps([s["name"] for s in seeds.SEEDS]))
    seeds.seed(tmpdb)
    w = tmpdb.get_watch(wid)
    assert w["sources"]["trefac"] == {"query": "mine"}                       # never overwrites
    assert w["sources"]["kindal"]["query"] == "リックオウエンス ジオバスケット" and "archivereloaded" in w["sources"]
    seeds.seed(tmpdb)
    assert tmpdb.get_watch(wid) == w                                         # one-off


def test_own_watches_get_the_shops_once_and_can_be_undone(tmpdb):
    brx = "margiela|マルジェラ"
    own = {**seeds.SEEDS[0], "name": "Maison Margiela hoodie", "must_include": "hoodie|パーカー", "sources": {
        "grailed": {"paths": ["maison-margiela/tops"]}, "yahoojp": {"query": "マルジェラ パーカー"},
        "vsp": {"query": "Maison Margiela hoodie", "brand": brx}, "marrkt": {"query": "mine"}}}
    wid = tmpdb.save_watch(own)
    goose = tmpdb.save_watch({**own, "name": "Golden Goose sneakers", "sources": {
        "vsp": {"query": "Golden Goose sneakers", "brand": "golden ?goose"}}})
    plain = tmpdb.save_watch({**own, "name": "No brand", "sources": {"grailed": {"paths": ["x"]}}})
    before = tmpdb.get_watch(wid)
    seeds.seed(tmpdb)
    w = tmpdb.get_watch(wid)
    assert w["sources"] == {**own["sources"], "kindal": {"query": "マルジェラ パーカー", "brand": brx},
                            "trefac": {"query": "マルジェラ パーカー", "brand": brx},
                            "archivereloaded": {"query": "Maison Margiela hoodie", "brand": brx}}
    assert {k: v for k, v in w.items() if k != "sources"} == {k: v for k, v in before.items() if k != "sources"}
    assert set(tmpdb.get_watch(goose)["sources"]) == {"vsp", "marrkt"}       # Archive Reloaded has no Golden Goose; no JP words
    assert tmpdb.get_watch(plain)["sources"] == {"grailed": {"paths": ["x"]}}
    saved = json.loads(tmpdb.get_setting("own_watch_sources_before_v7"))
    assert saved[str(wid)] == own["sources"] and str(plain) not in saved
    tmpdb.save_watch({"sources": saved[str(wid)]}, wid)                      # put back by hand...
    seeds.seed(tmpdb)
    assert tmpdb.get_watch(wid)["sources"] == own["sources"]                 # ...and it stays that way


def test_pages_name_the_new_shops(tmpdb):
    import app as A
    c = A.app.test_client()
    for path in ("/", "/search", "/shipping"):
        html = c.get(path).get_data(as_text=True)
        for name in ("Kindal", "TreFac Style", "Marrkt"):
            assert name in html, (path, name)
    assert "width=800" in A.hires("https://shop.kind.co.jp/cdn/shop/files/a_1.jpg?v=1&width=400")
    assert "/w480/" in A.hires("https://www.trefac.jp/image/item/1/w400/1_01.jpeg")


# ------------------------------------------------------------------ store filter (UI & filter parity)
STORES = ("Kindal", "TreFac Style", "Archive Reloaded", "Marrkt")


def _listing(i, platform, price=100):
    return {"platform": platform, "id": f"{platform}-{i}", "title": f"Rick Owens leather jacket no{i}", "price": price + i, "shipping": 0.0,
            "currency": "USD", "condition": "Used", "url": f"https://x.example/{platform.replace(' ', '')}/{i}", "image": "",
            "seller": f"s{i}", "location": "", "listed_at": "", "extra": "", "comp": platform == "Grailed"}


@pytest.fixture
def client(tmpdb):
    import app as A
    from dealsniper import scan
    wid = tmpdb.save_watch({"name": "RO", "niche": "outerwear", "query": "jacket", "must_include": "jacket", "sources": {},
                            "resell_platform": "grailed", "min_discount": 0.1, "min_profit": 1, "min_confidence": 0.1})
    scan.run_watch(tmpdb.get_watch(wid), analyse_images=False, send_alerts=False,
                   listings=[_listing(i, "Grailed", 900) for i in range(10)] + [_listing(20, "Kindal", 300), _listing(21, "Marrkt", 300)])
    c = A.app.test_client()
    c.wid = wid
    return c


def test_store_menu_lists_every_store_on_every_page(client):
    for path in ("/", f"/watch/{client.wid}", f"/watch/{client.wid}?tab=flagged", "/search", "/saved"):
        html = client.get(path).get_data(as_text=True)
        for s in STORES + ("Grailed", "Rakuma"):
            assert f'<option value="{s}"' in html, (path, s)


def test_store_filter_on_feed_watch_and_json(client):
    for path in ("/", f"/watch/{client.wid}"):
        html = client.get(path + "?platform=kindal").get_data(as_text=True)
        assert "x.example/Kindal/20" in html and "x.example/Marrkt" not in html and "x.example/Grailed" not in html
        assert '<option value="Kindal" selected' in html and "Marketplace: kindal" in html
        assert 'type="hidden" name="platform"' not in html                  # the menu itself carries it
    assert "Clear all" in client.get(f"/watch/{client.wid}?tab=flagged&platform=Kindal").get_data(as_text=True)
    for q in ("", "&q=leather"):
        j = client.get("/feed.json?platform=Kindal" + q).get_json()
        rows = j["deals"]
        assert rows and {r["platform"] for r in rows} == {"Kindal"} and j["filters"]["platform"] == "Kindal"


def test_store_filter_in_search(client, monkeypatch):
    j = client.post("/api/search", json={"hint": "rick owens jacket", "platform": "Marrkt"}).get_json()
    assert {r["platform"] for r in j["results"]} == {"Marrkt"}
    asked = []

    def run(name, params):
        asked.append(name)
        return [{**_listing(i, "Kindal"), "image": f"https://img.example/{i}.jpg"} for i in range(20)]
    plan = {**search.plan_live({}, "Rick Owens jacket"), "facets": facets.parse_args({"platform": "Kindal"})}
    cands, _ = search.live_candidates(None, plan, run=run, feat=lambda u: search._NO_PHOTO, budget=5)
    assert asked == ["kindal"] and len(cands) == 20    # only that store is asked, with a full share
    assert {p for ps in sources._SRC_PLATFORMS.values() for p in ps} == set(sources.REGION)
    assert set(search._SRC_FN) == set(sources._SRC_PLATFORMS)


def test_picking_one_store_searches_it_without_a_brand_and_shows_more(client):
    asked = {}

    def run(name, params):
        asked[name] = params
        return [{**_listing(i, "TreFac Style"), "url": f"https://x.example/t/{i}", "id": f"t{i}",
                 "image": f"https://img.example/{i}.jpg"} for i in range(60)]
    go = lambda hint, platform: search.live_candidates(
        None, {**search.plan_live({}, hint), "facets": facets.parse_args({"platform": platform})}, run=run,
        feat=lambda u: search._NO_PHOTO, budget=5, limit=search.TEXT_LIVE_MAX)[0]
    assert len(go("jacket", "TreFac Style")) == 60 and set(asked) == {"trefac"}      # all of them, not 14
    assert asked["trefac"] == {"query": search.plan_live({}, "jacket")["q_jp"]}
    asked.clear()
    go("jacket", "Marrkt")
    assert asked == {"marrkt": {"query": "jacket"}}
    asked.clear()
    go("jacket", "")
    assert asked and not set(NEW) & set(asked)                                       # all stores: still only with a brand
