"""Zero-shot photo tagger, brand/slug resolution, live visual search (merge + rerank,
no network), starter-watch seeding, and the 'Watch this item' flow."""
import io, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import numpy as np
import pytest

from dealsniper import search, seeds, sources, tagger, taxonomy, vision


@pytest.fixture(autouse=True)
def tmpdb(tmp_path, monkeypatch):
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    db._local.c = None
    db.init()
    yield db
    db._local.c = None


def label_vec(group, label):
    labels, m = tagger._load()[group]
    return m[labels.index(label)]


def unit(v):
    v = np.asarray(v, dtype=np.float32)
    return v / np.linalg.norm(v)


# ------------------------------------------------------------------ zero-shot tagger
def test_npz_matches_taxonomy_and_is_tiny():
    z = np.load(tagger.PATH)
    want = [(g, l) for g, l, _ in taxonomy.label_prompts()]
    assert list(zip(map(str, z["groups"]), map(str, z["labels"]))) == want
    assert z["emb"].shape == (len(want), 512)
    assert 100 <= len(want) <= 250
    assert os.path.getsize(tagger.PATH) < 400_000
    norms = np.linalg.norm(z["emb"].astype(np.float32), axis=1)
    assert np.allclose(norms, 1, atol=0.01)


@pytest.mark.parametrize("cat", ["hoodie", "puffer jacket", "loafers", "chelsea boots", "cargo pants", "crossbody bag"])
def test_tagger_recovers_category(cat):
    t = tagger.tag(label_vec("category", cat))
    assert t["category"] == cat
    assert t["categories"][0][0] == cat


def test_tagger_brand_needs_confidence():
    # a pure brand direction is recognised...
    t = tagger.tag(label_vec("brand", "Stone Island"))
    assert t["brand"] == "Stone Island"
    # ...but a garment-only embedding does not invent a brand with high confidence
    t2 = tagger.tag(unit(label_vec("category", "hoodie") + label_vec("brand", "")))
    assert t2["brand"] is None or t2["brand_p"] < search.BRAND_ROUTE_P


def test_tagger_color_and_describe():
    v = unit(label_vec("category", "leather jacket") + label_vec("color", "black") + label_vec("style", "leather"))
    t = tagger.tag(v)
    assert t["category"] == "leather jacket" and t["color"] == "black"
    assert "leather jacket" in tagger.describe(t) and "black" in tagger.describe(t)


def test_tagger_none_without_embedding():
    assert tagger.tag(None) is None
    assert tagger.describe(None) == ""


# ------------------------------------------------------------------ brand / slug resolution
@pytest.mark.parametrize("text,brand", [("Stone Island jacket", "Stone Island"), ("supreme hoodie", "Supreme"),
                                        ("Prada loafers", "Prada"), ("Bottega coat", "Bottega Veneta"),
                                        ("STÜSSY 8 ball hoodie", "Stüssy"), ("cdg play tee", "Comme des Garçons"),
                                        ("arcteryx beta", "Arc'teryx"), ("plain black hoodie", None)])
def test_find_brand(text, brand):
    assert taxonomy.find_brand(text) == brand


def test_brand_alias_is_word_bounded():
    assert taxonomy.find_brand("polyvans fabric") is None       # 'vans' inside a word
    assert taxonomy.find_brand("lvl 3 jacket") is None           # 'lv' inside a word


def test_resolve_brand_known_and_unknown():
    r = taxonomy.resolve_brand("stone island")
    assert r == {"brand": "Stone Island", "grailed": "stone-island", "poshmark": "Stone_Island",
                 "jp": "ストーンアイランド", "known": True}
    u = taxonomy.resolve_brand("Kiko Kostadinov")
    assert u["grailed"] == "kiko-kostadinov" and u["poshmark"] == "Kiko_Kostadinov" and not u["known"]
    assert taxonomy.slugify("Maison Kitsuné") == "maison-kitsune"


def test_curated_map_size_and_slugs():
    assert len(taxonomy.BRANDS) >= 50
    for k, (al, g, p, jp, cue) in taxonomy.BRANDS.items():
        assert g == g.lower() and " " not in g and " " not in p and jp and cue


@pytest.mark.parametrize("text,cat", [("Stone Island jacket", "jacket"), ("prada loafers", "loafers"),
                                      ("black puffer", "puffer jacket"), ("zip hoodie", "zip hoodie"),
                                      ("cargo pants", "cargo pants"), ("chelsea boots", "chelsea boots")])
def test_find_category(text, cat):
    assert taxonomy.find_category(text) == cat


def test_source_urls_for_any_brand_and_category():
    assert sources.grailed_url("categories/outerwear") == "https://www.grailed.com/categories/outerwear"
    assert sources.grailed_url("stone-island/outerwear") == "https://www.grailed.com/designers/stone-island/outerwear"
    u = sources.poshmark_url({"category": "Men-Jackets_&_Coats", "query": "black puffer"})
    assert u.startswith("https://poshmark.com/category/Men-Jackets_&_Coats?") and "query=black+puffer" in u
    assert sources.poshmark_url({"brand": "Stone_Island"}).startswith("https://poshmark.com/brand/Stone_Island?")


def test_parse_poshmark_category_page():
    page = 'x<script>window.__INITIAL_STATE__ = ' + json.dumps({"$_category": {"gridData": {"data": [
        {"id": "abc", "title": "Black puffer", "brand": "Moncler", "price_amount": {"val": "300", "currency_code": "USD"},
         "condition": "uln", "picture_url": "https://x/m_1.jpg", "creator_username": "s"}]}}}) + ';</script>'
    got = sources.parse_poshmark(page)
    assert got[0]["id"] == "poshmark-abc" and got[0]["price"] == 300


# ------------------------------------------------------------------ planning
def test_plan_photo_only_routes_by_category():
    tags = {"category": "puffer jacket", "color": "black", "style": None, "brand": "Moncler", "brand_p": 0.45}
    p = search.plan_live(tags)
    assert p["brand"] is None                                  # 45% is not sure enough to route
    assert p["queries"]["grailed"] == {"paths": ["categories/outerwear"]}
    assert p["queries"]["poshmark"]["category"] == "Men-Jackets_&_Coats"
    assert "black" in p["queries"]["poshmark"]["query"]
    assert p["queries"]["yahoojp"]["query"] == "黒 ダウンジャケット"
    assert p["queries"]["yahoojp_brand"]["query"].startswith("モンクレール")   # one extra guess, Yahoo JP only
    assert p["suspect_brand"] == "Moncler"


def test_plan_confident_photo_brand():
    p = search.plan_live({"category": "jacket", "color": None, "brand": "Stone Island", "brand_p": 0.8})
    assert p["brand"] == "Stone Island" and p["brand_source"] == "photo"
    assert p["queries"]["grailed"] == {"paths": ["stone-island/outerwear"]}


def test_plan_hint_beats_photo():
    tags = {"category": "hoodie", "color": "grey", "brand": "Nike", "brand_p": 0.9}
    p = search.plan_live(tags, "Stone Island shadow project jacket")
    assert p["brand"] == "Stone Island" and p["brand_source"] == "hint"
    assert p["category"] == "jacket"
    assert p["keywords"] == "shadow project jacket"
    assert p["queries"]["poshmark"] == {"brand": "Stone_Island", "query": "shadow project jacket"}
    assert p["queries"]["yahoojp"]["query"].startswith("ストーンアイランド")
    assert "yahoojp_brand" not in p["queries"]


def test_plan_unknown_brand_hint_and_product_page():
    p = search.plan_live({"category": "t-shirt"}, "Kiko Kostadinov")
    assert p["brand"] is None and p["queries"]["grailed"] == {"paths": ["categories/tops"]}
    assert p["queries"]["yahoojp"]["query"] == "kiko kostadinov Tシャツ"     # unknown brand words still searched
    p3 = search.plan_live({}, "Stone Island shadow project jacket")
    assert p3["queries"]["yahoojp"]["query"] == "ストーンアイランド shadow project ジャケット"
    prod = {"name": "8 Ball Hoodie", "brand": "Stüssy", "price_usd": 130.0, "url": "https://www.stussy.com/products/x"}
    p2 = search.plan_live({"category": "sweatshirt"}, "", prod)
    assert p2["brand"] == "Stüssy" and p2["brand_source"] == "product page" and p2["category"] == "hoodie"


# ------------------------------------------------------------------ live search (no network)
def L(i, platform, title, price=100, image=True):
    return {"platform": platform, "id": f"{platform}-{i}", "title": title, "price": price, "url": f"https://x/{platform}/{i}",
            "image": f"https://img/{platform}/{i}.jpg" if image else "", "condition": "Used", "extra": ""}


def fake_feat_factory(qemb):
    rng = np.random.default_rng(0)
    other = unit(rng.normal(size=512))

    def feat(url):
        good = "good" in url
        e = unit(qemb + 0.05 * other) if good else unit(other + 0.2 * qemb)
        return {"emb": e, "phash": "0" * 16 if good else "f" * 16, "dhash": "0" * 16 if good else "f" * 16,
                "color": [1.0] + [0.0] * 71 if good else [0.0] * 71 + [1.0]}
    return feat


def test_live_candidates_merge_filter_and_rerank():
    qemb = label_vec("category", "puffer jacket")
    qf = {"emb": qemb, "phash": "0" * 16, "dhash": "0" * 16, "color": [1.0] + [0.0] * 71}
    pages = {
        "grailed": [L(1, "Grailed", "Moncler Maya puffer"), L(2, "Grailed", "Dust bag only"), L(3, "Grailed", "no photo", image=False)],
        "poshmark": [L(4, "Poshmark", "WTB moncler puffer"), L(5, "Poshmark", "Black puffer jacket"), L(6, "Poshmark", "free", price=0)],
        "yahoojp": [L(7, "Yahoo JP", "モンクレール ダウンジャケット"), L(8, "Yahoo JP", "1:1 rep puffer jacket")],
    }

    def run(name, params):
        return pages[name]

    def feat(url):
        f = fake_feat_factory(qemb)
        return f(url.replace("/1.jpg", "/good1.jpg").replace("/7.jpg", "/good7.jpg"))

    plan = search.plan_live({"category": "puffer jacket", "color": "black"})
    cands, info = search.live_candidates(qf, plan, run=run, feat=feat, budget=5)
    ids = {c["id"] for c in cands}
    assert ids == {"Grailed-1", "Poshmark-5", "Yahoo JP-7", "Yahoo JP-8"}   # noise / no-photo / no-price dropped
    assert info["status"]["grailed"].startswith("ok") and info["embedded"] == 4
    ranked = search.rank_live(qf, cands, plan)
    assert [r["id"] for r in ranked][:2] in (["Grailed-1", "Yahoo JP-7"], ["Yahoo JP-7", "Grailed-1"])
    assert "Yahoo JP-8" not in [r["id"] for r in ranked]            # replica wording hidden by default
    assert "Yahoo JP-8" in [r["id"] for r in search.rank_live(qf, cands, plan, show_fakes=True)]
    assert all("emb" not in r for r in ranked) and all(r["live"] for r in ranked)


def test_live_candidates_survive_slow_and_blocked_sources(monkeypatch):
    monkeypatch.setattr(search, "SOURCE_BUDGET", 0.5)
    from dealsniper.fetch import Blocked

    def run(name, params):
        if name == "poshmark":
            time.sleep(1.5)
        if name == "yahoojp":
            raise Blocked("HTTP 403")
        return [L(1, "Grailed", "puffer")]

    plan = {"queries": {"grailed": {}, "poshmark": {}, "yahoojp": {}}, "keywords": "puffer", "category": None}
    qemb = label_vec("category", "puffer jacket")
    cands, info = search.live_candidates({"emb": qemb}, plan, run=run, feat=fake_feat_factory(qemb), budget=3)
    assert info["status"]["poshmark"] == "timed out" and info["status"]["yahoojp"].startswith("blocked")
    assert len(cands) == 1


def test_rank_live_category_bonus():
    q = {"emb": unit(np.ones(512)), "phash": "0" * 16, "dhash": "0" * 16, "color": None}
    a = {"id": "a", "emb": q["emb"], "phash": "f" * 16, "dhash": "f" * 16, "color": None, "cat": "loafers"}
    b = {**a, "id": "b", "cat": "hoodie"}
    r = search.rank_live(q, [b, a], {"category": "loafers"})
    assert r[0]["id"] == "a" and r[0]["parts"]["category"] == 0.08 and "category" not in r[1]["parts"]


def test_merge_results_keeps_strong_indexed_and_dedupes():
    live = [{"url": "u1", "title": "A", "phash": "1", "sim": 0.6}, {"url": "u2", "title": "A", "phash": "1", "sim": 0.59},
            {"url": "u3", "title": "B", "phash": "2", "sim": 0.4}]
    indexed = [{"url": "u1", "title": "A", "phash": "1", "sim": 0.7}, {"url": "u9", "title": "Z", "phash": "9", "sim": 0.2},
               {"url": "u8", "title": "Y", "phash": "8", "sim": 0.58}]
    m = search.merge_results(indexed, live)
    assert [r["url"] for r in m] == ["u1", "u8", "u3"]


def test_looks_like_image_url():
    assert search.looks_like_image_url("https://x.com/a/b.JPG?w=3")
    assert search.looks_like_image_url("https://di2ponv0v5otw.cloudfront.net/posts/2026/1/m_x")
    assert not search.looks_like_image_url("https://www.stussy.com/products/8-ball-hoodie")


# ------------------------------------------------------------------ seeds
def test_seed_idempotent_and_enables_paused(tmpdb):
    db = tmpdb
    n = seeds.seed(db)
    assert n == len(seeds.SEEDS) >= 12
    names = [w["name"] for w in db.get_watches()]
    assert len(names) == len(set(names))
    assert seeds.seed(db) == 0
    assert all(w["enabled"] for w in db.get_watches())


def test_seed_upgrade_from_v1(tmpdb):
    db = tmpdb
    for s in seeds.SEEDS[:6]:   # v1 database: 6 starters, 3 paused, no seed bookkeeping
        d = dict(s)
        if s["name"] in seeds.ENABLE_V2:
            d["enabled"] = 0
        db.save_watch(d)
    db.save_watch({"name": "My own watch", "sources": {}, "enabled": 0})
    added = seeds.seed(db)
    ws = db.get_watches()
    assert added == len(seeds.SEEDS) - 6
    assert len([w for w in ws if w["name"] != "My own watch"]) == len(seeds.SEEDS)
    assert all(w["enabled"] for w in ws if w["name"] in seeds.ENABLE_V2)
    assert not [w for w in ws if w["name"] == "My own watch"][0]["enabled"]   # user watches untouched
    # an admin later deletes a starter and re-pauses one: neither is undone on restart
    gone = [w for w in ws if w["name"] == seeds.SEEDS[-1]["name"]][0]
    db.delete_watch(gone["id"])
    paused = [w for w in ws if w["name"] == seeds.ENABLE_V2[0]][0]
    db.save_watch({"enabled": 0}, paused["id"])
    assert seeds.seed(db) == 0
    assert seeds.SEEDS[-1]["name"] not in [w["name"] for w in db.get_watches()]
    assert not db.get_watch(paused["id"])["enabled"]


# ------------------------------------------------------------------ "Watch this item"
def test_watch_prefill_from_plan():
    plan = search.plan_live({"category": "loafers", "color": "black"}, "Prada loafers")
    pre = search.watch_prefill(plan, None, "tok123")
    assert pre["poshmark_brand"] == "Prada" and pre["grailed_paths"] == "prada/footwear"
    assert pre["yahoojp_query"] == "プラダ ローファー" and pre["niche"] == "footwear"
    assert pre["must_include"] == "loafers|ローファー" and pre["ref_token"] == "tok123"
    prod = {"name": "8 Ball Hoodie", "brand": "Stüssy", "price_usd": 130.0, "url": "https://www.stussy.com/p"}
    pre2 = search.watch_prefill(search.plan_live({}, "", prod), prod, None)
    assert pre2["name"] == "8 Ball Hoodie" and pre2["retail"] == 130 and pre2["product_url"] == "https://www.stussy.com/p"


def test_watch_this_item_flow(tmpdb, monkeypatch):
    import app as A
    monkeypatch.setattr(A, "is_admin", lambda: True)
    qf = {"phash": "0" * 16, "dhash": "0" * 16, "color": [0.5, 0.5], "emb": unit(np.ones(512)), "thumb": b"\xff\xd8jpeg"}
    tok = search.save_search_ref(qf, "https://img/x.jpg")
    pre = search.watch_prefill(search.plan_live({"category": "jacket"}, "Stone Island jacket"), None, tok)
    c = A.app.test_client()
    r = c.get("/watches/new", query_string=pre)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and 'value="Stone_Island"' in html and tok in html and "stone-island/outerwear" in html
    r = c.post("/watches/new", data={**pre, "enabled": "1"})
    assert r.status_code == 302
    from dealsniper import db
    w = [w for w in db.get_watches() if w["name"] == pre["name"]][0]
    assert w["sources"]["poshmark"]["brand"] == "Stone_Island"
    with db.conn() as cx:
        refs = cx.execute("SELECT * FROM refs WHERE watch_id=?", (w["id"],)).fetchall()
    assert len(refs) == 1 and refs[0]["source"] == "visual search" and refs[0]["image_url"] == "https://img/x.jpg"
    assert search.attach_search_ref(w["id"], "nope") is False


def test_search_page_renders_live_results(tmpdb, monkeypatch):
    import app as A
    monkeypatch.setattr(A, "is_admin", lambda: True)
    qf = {"phash": "0" * 16, "dhash": "0" * 16, "color": None, "emb": label_vec("category", "loafers"), "thumb": b"x"}
    monkeypatch.setattr(search, "resolve_query", lambda upload=None, url=None: (qf, None, url))

    def fake_live(qf_, plan, **k):
        return [{**L(1, "Grailed", "Prada loafers"), "emb": qf["emb"], "phash": "0" * 16, "dhash": "0" * 16, "color": None,
                 "verdict": "Live · not yet assessed", "auth_score": None, "reasons": [], "live": True, "cat": "loafers"}], \
            {"status": {"grailed": "ok (1)"}, "fetched": 1, "considered": 1, "embedded": 1, "skipped": 0, "t_pages": 0.1, "t_total": 0.2}
    monkeypatch.setattr(search, "live_candidates", fake_live)
    r = A.app.test_client().post("/search", data={"image_url": "https://img/q.jpg", "hint": "Prada loafers", "mode": "live"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "Prada loafers" in html and "Watch this item" in html and "brand: Prada" in html
    assert "Detected:" in html and "live" in html


def test_merge_drops_wrong_garment_indexed_when_category_known():
    live = [{"url": "u1", "title": "hoodie", "phash": "1", "sim": 0.5, "parts": {"category": 0.08}}]
    indexed = [{"url": "i1", "title": "Alpha SV jacket", "phash": "2", "sim": 0.62, "parts": {"clip": 0.89}},
               {"url": "i2", "title": "Stussy hoodie", "phash": "3", "sim": 0.6, "parts": {"clip": 0.9, "category": 0.08}}]
    m = search.merge_results(indexed, live, need_category=True)
    assert [r["url"] for r in m] == ["i2", "u1"]


def test_one_live_search_at_a_time():
    assert not search.live_busy()
    search.LIVE_LOCK.acquire()
    try:
        assert search.live_busy()
        with pytest.raises(search.SearchError):
            search.live_candidates({}, {"queries": {}}, budget=0.1)
    finally:
        search.LIVE_LOCK.release()
    assert not search.live_busy()


def test_merge_keeps_only_named_brand_from_index():
    live = [{"url": "u1", "title": "Stone Island Nylon Tela", "phash": "1", "sim": 0.43, "parts": {"category": 0.08}}]
    indexed = [{"url": "i1", "title": "Yohji Yamamoto leather jacket", "phash": "2", "sim": 0.66, "parts": {"category": 0.03}},
               {"url": "i2", "title": "ストーンアイランド ジャケット", "phash": "3", "sim": 0.6, "parts": {"category": 0.08}}]
    m = search.merge_results(indexed, live, need_category=True, brand="Stone Island")
    assert [r["url"] for r in m] == ["i2", "u1"]
    assert "stone island" in search.brand_terms("Stone Island") and search.brand_terms(None) == []
