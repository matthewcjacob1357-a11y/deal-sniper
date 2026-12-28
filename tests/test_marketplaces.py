"""v3 marketplaces: 2nd Street USA, VSP Consignment (Shopify search), Rakuma (JP) and
Bunjang Global (KR). Saved-page parsers, edge cases, FX + landed cost, brand filtering,
watch migration, scan integration and live visual search wiring. No network."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import numpy as np
import pytest

from dealsniper import authenticity, scan, scoring, search, seeds, sources

FX = os.path.join(os.path.dirname(__file__), "fixtures")


def fx(name):
    return open(os.path.join(FX, name), encoding="utf-8").read()


@pytest.fixture(autouse=True)
def tmpdb(tmp_path, monkeypatch):
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    db._local.c = None
    db.init()
    sources._FX.clear()
    yield db
    db._local.c = None


KEYS = {"platform", "id", "title", "price", "shipping", "currency", "condition", "url", "image", "seller",
        "location", "listed_at", "size", "extra"}


# ------------------------------------------------------------------ 2nd Street USA
def test_parse_2ndstreet_fixture():
    items = sources.parse_2ndstreet(fx("secondstreet_rick.html"))
    assert len(items) == 6
    for l in items:
        assert KEYS <= set(l) and l["platform"] == "2nd Street USA" and l["currency"] == "USD"
        assert l["url"].startswith("https://ec.2ndstreetusa.com/products/") and l["id"].startswith("2nd-")
        assert l["image"].startswith("https://ec.2ndstreetusa.com/cdn/shop/") and "width=400" in l["image"]
        assert "crop=" not in l["image"] and "height=" not in l["image"]
        assert l.get("comp") is not False and not l.get("import")       # domestic: part of the US comp pool
        assert "/" not in l["title"] and l["price"] > 20
    first = items[0]
    assert first["title"].startswith("RICK OWENS DRKSHDW T-Shirt") and first["size"] == "M" and first["price"] == 129.9


def test_secondstreet_wrapper_url_and_brand_filter(monkeypatch):
    seen = []

    def fake_get(url, **k):
        seen.append(url)
        return fx("secondstreet_rick.html").encode()
    monkeypatch.setattr(sources, "get", fake_get)
    all_ = sources.secondstreet({"query": "rick owens"}, "")
    drk = sources.secondstreet({"query": "rick owens", "brand": "drkshdw"}, "")
    assert seen[0].startswith("https://ec.2ndstreetusa.com/search?") and "q=rick+owens" in seen[0] and "type=product" in seen[0]
    assert len(all_) == 6 and 0 < len(drk) < 6 and all("drkshdw" in l["title"].lower() for l in drk)


# ------------------------------------------------------------------ VSP Consignment
def test_parse_vsp_fixture_is_import_and_not_comp():
    items = sources.parse_vsp(fx("vsp_rick.html"))
    assert len(items) == 6
    for l in items:
        assert l["platform"] == "VSP" and l["import"] is True and l["comp"] is False and l["landed"] == "ca"
        assert l["url"].startswith("https://www.vspconsignment.com/products/") and l["image"].startswith("https://")
        assert l["title"].startswith("Rick Owens")
    assert items[0]["price"] == 339.0   # presentment (USD) price from the page, not the CAD base price


def test_shopify_non_usd_page_is_converted(monkeypatch):
    html = fx("vsp_rick.html").replace('"active":"USD"', '"active":"CAD"')
    monkeypatch.setenv("DS_CAD_USD", "0.5")
    items = sources.parse_vsp(html)
    assert items[0]["price"] == pytest.approx(169.5)


def test_shopify_edge_cases():
    assert sources.parse_shopify_search("", "https://x", "X", "x") == []
    assert sources.parse_shopify_search("<script>var meta = {broken;\n</script>", "https://x", "X", "x") == []
    meta = {"products": [{"id": 1, "handle": "h1", "vendor": "Prada", "variants": [{"price": 50000, "name": "Coat"}]},
                         {"id": 2, "handle": "", "vendor": "Prada", "variants": [{"price": 100}]},          # no handle
                         {"id": 3, "handle": "h3", "vendor": "Prada", "variants": [{"price": 0, "name": "x"}]}]}  # no price
    html = ('<script>var meta = ' + json.dumps(meta) + ';\n</script>'
            '<a href="/products/h1"><img src="//shop.example/cdn/shop/files/logo.png" alt="Shop logo"></a>')
    items = sources.parse_shopify_search(html, "https://shop.example", "X", "x", rate=1.0)
    assert len(items) == 1 and items[0]["title"] == "Prada Coat" and items[0]["price"] == 500.0
    assert items[0]["image"] == ""          # an image whose alt text doesn't name the item is rejected


# ------------------------------------------------------------------ Rakuma
def test_parse_rakuma_fixture():
    items = sources.parse_rakuma(fx("rakuma_rick.html"), 0.0065)
    assert len(items) == 4
    for l in items:
        assert KEYS <= set(l) and l["platform"] == "Rakuma" and l["import"] is True and l["comp"] is False
        assert l["landed"] == "jp" and l["location"] == "Japan" and l["extra"].startswith("JPY ")
        assert l["url"].startswith("https://item.fril.jp/") and l["image"].startswith("https://img.fril.jp/")
        assert l["seller"].isdigit() and l["id"].startswith("rk-")
    assert items[0]["price"] == pytest.approx(220990 * 0.0065, abs=0.01)
    assert "Rick Owens" in items[0]["title"]


def test_rakuma_skips_sold_and_incomplete_boxes():
    box = fx("rakuma_rick.html").split('<div class="item-box">')[1]
    sold = box.replace('item-box__icon-section"> </div>', 'item-box__icon-section"><span>SOLD</span></div>')
    sold = sold.replace('item-box__icon-section">', 'item-box__icon-section"><span>SOLD</span>', 1) if sold == box else sold
    no_price = box.replace('data-content="JPY"', 'data-content="XXX"')
    html = '<div class="item-box">' + sold + '<div class="item-box">' + no_price + '<div class="item-box">' + box
    items = sources.parse_rakuma(html, 0.0065)
    assert len(items) == 1
    assert sources.parse_rakuma("<html></html>", 0.0065) == []


def test_rakuma_wrapper_uses_default_order(monkeypatch):
    seen = []
    monkeypatch.setattr(sources, "get", lambda url, **k: seen.append(url) or fx("rakuma_rick.html").encode())
    monkeypatch.setenv("DS_JPY_USD", "0.0065")
    items = sources.rakuma({"query": "リックオウエンス", "brand": "rick ?owens|リック ?オウエンス"}, "")
    assert seen[0].startswith("https://fril.jp/s?query=") and "sort" not in seen[0]   # sort/status params are robots-disallowed
    assert len(items) == 4


# ------------------------------------------------------------------ Bunjang Global
def test_parse_bunjang_fixture():
    items = sources.parse_bunjang(fx("bunjang_rick.html"))
    assert len(items) == 6
    for l in items:
        assert KEYS <= set(l) and l["platform"] == "Bunjang" and l["currency"] == "USD"
        assert l["import"] is True and l["comp"] is False and l["landed"] == "kr" and l["location"] == "Korea"
        assert l["url"].startswith("https://globalbunjang.com/product/") and "_w360." in l["image"]
    assert items[0]["price"] == 185.11 and items[0]["id"] == "bj-459683113"


def test_bunjang_edge_cases(monkeypatch):
    doc = {"@type": "SearchResultsPage", "mainEntity": {"itemListElement": [
        {"item": {"name": "sold one", "url": "https://globalbunjang.com/product/1", "image": "a_w840.jpg",
                  "offers": {"price": "10", "priceCurrency": "USD", "availability": "https://schema.org/SoldOut"}}},
        {"item": {"name": "won priced", "url": "https://globalbunjang.com/product/2", "image": ["b_w840.jpg"],
                  "offers": {"price": "100000", "priceCurrency": "KRW", "availability": "https://schema.org/InStock"}}},
        {"item": {"name": "bad price", "url": "https://globalbunjang.com/product/3",
                  "offers": {"price": "n/a", "priceCurrency": "USD"}}},
    ]}}
    monkeypatch.setenv("DS_KRW_USD", "0.0007")
    html = ('<script type="application/ld+json">{not json}</script>'
            '<script type="application/ld+json">' + json.dumps(doc) + '</script>')
    items = sources.parse_bunjang(html)
    assert [l["id"] for l in items] == ["bj-2"] and items[0]["price"] == pytest.approx(70.0)
    assert items[0]["image"] == "b_w360.jpg"
    assert sources.parse_bunjang("") == []


# ------------------------------------------------------------------ FX + landed cost
def test_fx_usd_env_cache_and_fallback(monkeypatch):
    assert sources.fx_usd("USD") == 1.0
    monkeypatch.setenv("DS_GBP_USD", "1.3")
    assert sources.fx_usd("gbp") == 1.3

    def boom(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(sources, "get", boom)
    assert sources.fx_usd("KRW") == sources._FX_FALLBACK["KRW"]
    monkeypatch.setattr(sources, "get", lambda *a, **k: b'{"rates": {"USD": 0.75}}')
    sources._FX.clear()
    assert sources.fx_usd("CAD") == 0.75
    monkeypatch.setattr(sources, "get", boom)
    assert sources.fx_usd("CAD") == 0.75          # cached for a day


def test_landed_cost_profiles(monkeypatch):
    """landed_cost = the shipping predictor's total to a US door (proxy fees + intl shipping by weight + duty)."""
    from dealsniper import shipping
    monkeypatch.setenv("DS_JPY_USD", "0.0064")
    monkeypatch.setenv("DS_KRW_USD", "0.0007")
    w = {"import_duty": 0.15}
    assert scoring.landed_cost({"price": 200}, w) == 0.0
    jp = {"price": 200, "import": True, "landed": "jp", "platform": "Yahoo JP", "title": "hoodie", "shipping": 5.0}
    assert scoring.landed_cost(jp, w) == pytest.approx(shipping.quote(jp, "US", w)["total"])
    # watch.import_ship overrides only the international leg (fee + duty stay)
    q = shipping.quote(jp, "US", {**w, "import_ship": 20})
    assert q["intl"] == 20 and q["override"] and scoring.landed_cost(jp, {**w, "import_ship": 20}) == pytest.approx(500 * 0.0064 + 20 + 30)
    kr = {"price": 200, "import": True, "landed": "kr", "platform": "Bunjang", "title": "hoodie", "shipping": None}
    assert scoring.landed_cost(kr, w) == pytest.approx(shipping.quote(kr, "US", w)["total"]) and shipping.quote(kr, "US", w)["duty"] == 30
    ca = {"price": 200, "import": True, "landed": "ca", "platform": "VSP", "title": "tee"}
    assert scoring.landed_cost(ca, {**w, "import_duty": 0.1}) == pytest.approx(25 + 20)


def test_score_includes_landed_cost_for_each_import_kind():
    from dealsniper import shipping
    base = scoring.baseline([500] * 12, 1.0)
    w = {"resell_platform": "grailed", "ship_out": 15, "import_duty": 0.15, "import_ship": 35}
    dom = scoring.score({"price": 250, "shipping": 0, "platform": "2nd Street USA", "condition": "Used"}, base, w)
    kr = scoring.score({"price": 250, "shipping": None, "platform": "Bunjang", "condition": "Used", "import": True, "landed": "kr"}, base, w)
    assert dom["import_cost"] == 0 and kr["import_cost"] == pytest.approx(35 + 37.5 + 9000 * shipping._fx("KRW"))   # intl override + 15% duty + KRW 4k domestic + 5k forwarding
    assert kr["ship"]["country"] == "US" and kr["ship"]["intl"] == 35 and dom["ship"] is None
    assert kr["net_profit"] < dom["net_profit"] and kr["confidence"] < dom["confidence"]   # landed cost + lower trust


def test_platform_trust_and_peer_signals():
    for p in ("2nd Street USA", "VSP", "Rakuma", "Bunjang"):
        assert p in scoring.PLATFORM_TRUST
    assert {"Rakuma", "Bunjang"} <= authenticity.PEER


# ------------------------------------------------------------------ watches
def test_seed_v3_adds_marketplaces_to_existing_watches(tmpdb):
    db = tmpdb
    old = {k: v for k, v in seeds.SEEDS[1].items()}
    old["sources"] = {"grailed": {"paths": ["rick-owens/footwear"]}, "yahoojp": {"query": "リックオウエンス ジオバスケット"},
                      "bunjang": {"query": "custom user query"}}
    old["must_include"] = "geobasket|ジオバスケット"
    wid = db.save_watch(old)
    db.set_setting("seeds_applied", json.dumps([s["name"] for s in seeds.SEEDS]))
    db.set_setting("seeds_v2_enabled", "1")
    seeds.seed(db)
    w = db.get_watch(wid)
    assert {"secondstreet", "rakuma", "bunjang"} <= set(w["sources"])
    assert w["sources"]["rakuma"]["query"] == "リックオウエンス ジオバスケット"
    assert w["sources"]["bunjang"] == {"query": "custom user query"}          # never overwrites a configured source
    assert "지오바스켓" in w["must_include"] and w["must_include"].startswith("geobasket|ジオバスケット")
    before = db.get_watch(wid)
    seeds.seed(db)
    assert db.get_watch(wid) == before                                       # one-off


def test_fresh_seeds_include_new_sources():
    for s in seeds.SEEDS:
        assert {"secondstreet", "bunjang", "rakuma"} <= set(s["sources"]), s["name"]
        assert all(set(s["sources"]) <= set(sources.FASHION_SOURCES) for s in seeds.SEEDS)
        assert len(s["must_include"]) <= 200
    assert sum("vsp" in s["sources"] for s in seeds.SEEDS) >= 3


def test_scan_keeps_imports_out_of_comps_and_prices_landed(tmpdb):
    wid = tmpdb.save_watch({"name": "RO", "niche": "outerwear", "query": "jacket", "must_include": "jacket|자켓|ジャケット",
                            "sources": {}, "resell_platform": "grailed", "min_discount": 0.2, "min_profit": 10,
                            "min_confidence": 0.1, "import_duty": 0.15})

    def L(i, title, price, platform, **kw):
        return {"platform": platform, "id": f"{platform}-{i}", "title": title, "price": price, "shipping": 0.0,
                "currency": "USD", "condition": "Used", "url": f"https://x/{i}", "image": "", "seller": f"s{i}",
                "location": "", "listed_at": "", "extra": "", **kw}
    comps = [L(i, f"Rick Owens leather jacket {i}", 900 + 10 * i, "2nd Street USA") for i in range(10)]
    imports = [L("k", "릭오웬스 레더 자켓", 400, "Bunjang", comp=False, landed="kr", **{"import": True}),
               L("r", "リックオウエンス レザージャケット", 380, "Rakuma", comp=False, landed="jp", **{"import": True}),
               L("v", "Rick Owens Leather Jacket", 420, "VSP", comp=False, landed="ca", **{"import": True})]
    scan.run_watch(tmpdb.get_watch(wid), listings=comps + imports, analyse_images=False)
    with tmpdb.conn() as c:
        rows = {r["id"]: r for r in c.execute("SELECT id, comp, math, platform FROM listings WHERE watch_id=?", (wid,))}
        assert len(tmpdb.comp_prices(c, wid)) == 10
    for i in ("Bunjang-k", "Rakuma-r", "VSP-v"):
        assert rows[i]["comp"] == 0 and json.loads(rows[i]["math"])["import_cost"] > 0
    assert rows["2nd Street USA-0"]["comp"] == 1


# ------------------------------------------------------------------ live visual search
def test_plan_live_queries_new_marketplaces():
    p = search.plan_live({}, "Stone Island jacket")
    q = p["queries"]
    assert q["secondstreet"]["query"] == "Stone Island jacket" and "stone ?island" in q["secondstreet"]["brand"]
    assert q["bunjang"] == {"query": "Stone Island jacket"}
    assert q["rakuma"]["query"] == p["q_jp"] and q["vsp"]["query"] == "Stone Island jacket"
    unknown = search.plan_live({}, "Obscurebrandxyz jacket")["queries"]
    assert "vsp" not in unknown and "rakuma" in unknown
    photo_only = search.plan_live({"category": "puffer jacket", "color": "black"})["queries"]
    assert "secondstreet" in photo_only and "brand" not in photo_only["secondstreet"] and "vsp" not in photo_only


def test_brand_regex_matches_all_scripts():
    import re
    from dealsniper import taxonomy
    rx = re.compile(search.brand_regex(taxonomy.resolve_brand("Rick Owens")), re.I)
    assert rx.search("RICK OWENS DRKSHDW T-Shirt") and rx.search("Rickowens geobasket") and rx.search("リックオウエンス ジオバスケット")
    assert not rx.search("Margiela GAT") and search.brand_regex(None) == ""


def test_live_search_with_all_sources_keeps_thumbnail_budget():
    rng = np.random.default_rng(1)
    qemb = rng.normal(size=512).astype(np.float32)
    qemb /= np.linalg.norm(qemb)
    plan = search.plan_live({}, "Stone Island jacket")
    assert len(plan["queries"]) >= 7

    def run(name, params):
        return [{"platform": name, "id": f"{name}-{i}", "title": f"Stone Island jacket {i}", "price": 100 + i,
                 "url": f"https://x/{name}/{i}", "image": f"https://img/{name}/{i}.jpg", "condition": "Used", "extra": ""}
                for i in range(20)]

    def feat(url):
        return {"emb": qemb, "phash": "0" * 16, "dhash": "0" * 16, "color": None}
    cands, info = search.live_candidates({"emb": qemb}, plan, run=run, feat=feat, budget=5)
    assert info["considered"] <= search.LIVE_MAX and len(cands) <= search.LIVE_MAX
    assert {c["platform"] for c in cands} >= {"secondstreet", "rakuma", "bunjang", "vsp", "grailed"}
    assert all(v.startswith("ok") for v in info["status"].values())


def test_run_source_routes_new_marketplaces(monkeypatch):
    called = {}
    for n in ("secondstreet", "rakuma", "bunjang", "vsp"):
        monkeypatch.setitem(sources.SOURCES, n, lambda p, q, timeout=0, n=n: called.setdefault(n, (p, q)) and [])
    monkeypatch.setattr(search, "SOURCES", sources.SOURCES)
    for n in ("secondstreet", "rakuma", "bunjang", "vsp"):
        search._run_source(n, {"query": "x"})
    assert set(called) == {"secondstreet", "rakuma", "bunjang", "vsp"}


def test_search_page_shows_new_marketplace_labels(tmpdb, monkeypatch):
    import app as A
    qf = {"phash": "0" * 16, "dhash": "0" * 16, "color": None, "emb": np.ones(512, dtype=np.float32) / np.sqrt(512), "thumb": b"x"}
    monkeypatch.setattr(search, "resolve_query", lambda upload=None, url=None: (qf, None, url))

    def fake_live(qf_, plan, **k):
        c = {"platform": "Bunjang", "id": "bj-1", "title": "Stone Island ghost jacket", "price": 210, "url": "https://globalbunjang.com/product/1",
             "image": "https://media.bunjang.co.kr/product/1_w360.jpg", "condition": "Not specified", "extra": "",
             "emb": qf["emb"], "phash": "0" * 16, "dhash": "0" * 16, "color": None, "verdict": "Live · not yet assessed",
             "auth_score": None, "reasons": [], "live": True, "cat": None}
        return [c], {"status": {"grailed": "ok (5)", "secondstreet": "ok (36)", "rakuma": "ok (40)", "bunjang": "ok (30)", "vsp": "ok (12)"},
                     "fetched": 123, "considered": 1, "embedded": 1, "skipped": 0, "t_pages": 1.0, "t_total": 2.0}
    monkeypatch.setattr(search, "live_candidates", fake_live)
    html = A.app.test_client().post("/search", data={"image_url": "https://img/q.jpg", "hint": "Stone Island jacket", "mode": "live"}).get_data(as_text=True)
    for label in ("2nd Street USA", "Rakuma (JP)", "Bunjang Global (KR)", "VSP Consignment (CA)", "Stone Island ghost jacket"):
        assert label in html, label
    assert "Bunjang · KR" in html


def test_simple_watch_form_adds_new_marketplaces():
    import app as A
    src = A._sources_from_simple({"grailed_paths": "rick-owens/footwear", "poshmark_brand": "Rick_Owens",
                                  "query": "geobasket", "yahoojp_query": "リックオウエンス ジオバスケット"})
    assert src["secondstreet"]["query"] == "Rick Owens geobasket" and src["bunjang"]["query"] == "Rick Owens geobasket"
    assert src["rakuma"]["query"] == "リックオウエンス ジオバスケット" and "vsp" in src
    assert set(src) <= set(sources.FASHION_SOURCES)


def test_feed_and_sources_pages_show_marketplaces(tmpdb):
    import app as A
    seeds.seed(tmpdb)
    c = A.app.test_client()
    html = c.get("/sources").get_data(as_text=True)
    for k in ("secondstreet", "rakuma", "bunjang", "vsp"):
        assert k in html
    assert c.get("/").status_code == 200 and c.get("/?platform=Rakuma").status_code == 200
    assert "2nd Street USA" in c.get("/").get_data(as_text=True)
