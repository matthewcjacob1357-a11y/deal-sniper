import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

FX = os.path.join(os.path.dirname(__file__), "fixtures")


@pytest.fixture(autouse=True)
def tmpdb(tmp_path, monkeypatch):
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    db.init()
    yield db


def L(id, title, price, platform="Grailed", ship=0.0, cond="Used"):
    return {"platform": platform, "id": id, "title": title, "price": price, "shipping": ship, "currency": "USD",
            "condition": cond, "url": f"https://x/{id}", "image": "", "seller": "", "location": "",
            "listed_at": "", "extra": ""}


# ---------------- scoring
from dealsniper import filters, scoring, scan, sources


def test_baseline_trims_outliers_and_reports_spread():
    b = scoring.baseline([400, 410, 420, 430, 440, 450, 3000, 5])
    assert b["median"] == pytest.approx(425, abs=1)
    assert b["trimmed"] == 2 and b["n"] == 6
    assert b["spread"] < 0.1


def test_baseline_empty():
    assert scoring.baseline([])["median"] is None


def test_fee_tiers():
    assert scoring.fee_for("ebay", 100) == pytest.approx(13.6 + 0.40)
    assert scoring.fee_for("grailed", 100) == pytest.approx(100 * 0.0949 + 0.49, abs=0.01)   # 6% tier
    assert scoring.fee_for("grailed", 200) == pytest.approx(200 * 0.1249 + 0.49, abs=0.01)   # 9% tier
    assert scoring.fee_for("depop", 100) == pytest.approx(3.75)
    assert scoring.fee_for("local", 500) == 0
    assert scoring.fee_for("poshmark", 10) == 2.95


def test_net_profit_math():
    base = scoring.baseline([500] * 12)
    w = {"resell_platform": "ebay", "ship_out": 15}
    m = scoring.score(L("a", "x", 300, ship=10), base, w)
    # 500 - (68 + .40) - 15 - 310
    assert m["net_profit"] == pytest.approx(500 - 68.40 - 15 - 310, abs=0.01)
    assert m["discount"] == pytest.approx(0.4)
    assert m["score"] > 60


def test_overpriced_scores_zero_and_no_alert():
    base = scoring.baseline([500] * 12)
    m = scoring.score(L("a", "x", 520), base, {"resell_platform": "ebay"})
    assert m["net_profit"] < 0 and m["score"] == 0
    assert not scoring.is_alert(m, {})


def test_too_good_to_be_true_penalised():
    base = scoring.baseline([500] * 12)
    real = scoring.score(L("a", "x", 300), base, {})
    scam = scoring.score(L("b", "x", 80), base, {})
    assert scam["confidence"] < real["confidence"] * 0.5


def test_thin_or_noisy_comps_lower_confidence():
    tight = scoring.baseline([500] * 12)
    thin = scoring.baseline([500, 520])
    noisy = scoring.baseline([200, 350, 500, 650, 800, 950, 1100, 1250])
    l = L("a", "x", 300)
    assert scoring.confidence(thin, l) < scoring.confidence(tight, l)
    assert scoring.confidence(noisy, l) < scoring.confidence(tight, l)


# ---------------- filters
W = {"must_include": "", "exclude": ""}


@pytest.mark.parametrize("title,reason", [
    ("Maison Margiela GAT box only", "accessory"),
    ("Margiela dust bag", "accessory"),
    ("Rick Owens garment bag + hangers", "accessory"),
    ("Geobasket replacement laces", "accessory"),
    ("Rick Owens Geobasket left shoe only", "incomplete"),
    ("Arc'teryx Alpha SV for parts", "incomplete"),
    ("Rick Owens Geobasket 1:1 rep", "replica"),
    ("Geobasket UA pk batch", "replica"),
    ("Geobasket mirror quality", "replica"),
    ("Rick Owens Geobasket White EU 44 ifykyk", "replica"),
    ("Arc'teryx Alpha SV replica", "replica"),
    ("Not authentic Stone Island shadow", "replica"),
    ("WTB Rick Owens Geobasket 43", "wanted"),
    ("ISO: Margiela GAT 42", "wanted"),
    ("Margiela GAT pre-order", "pre-order"),
    ("Rick Owens Kids Geobaskets Size 2", "kids"),
    ("Arcteryx nylon jacket ベータAR シータAR ガンマLT スコーミッシュ アルファSV", "keyword-stuffed"),
])
def test_noise_rejected(title, reason):
    ok, why = filters.classify(L("x", title, 100), W)
    assert not ok, title
    assert reason in why, (title, why)


@pytest.mark.parametrize("title", [
    "Maison Margiela Replica GAT sneakers size 42",      # 'Replica' is a real Margiela line
    "Maison Margiela GAT Low Silver Mirror",             # colourway, not 'mirror quality'
    "Rick Owens Geobasket black milk 43",
    "Arc'teryx Alpha SV jacket 24k black M",
    "Rick Owens DRKSHDW Ramones low 42",
])
def test_real_items_pass(title):
    ok, why = filters.classify(L("x", title, 100), W)
    assert ok, (title, why)


def test_must_include_and_exclude():
    w = {"must_include": "alpha|beta, sv|jacket", "exclude": "pants, vest"}
    assert filters.classify(L("a", "Arcteryx Alpha SV 2023", 400), w)[0]
    assert not filters.classify(L("b", "Arcteryx Atom LT hoody", 200), w)[0]
    assert not filters.classify(L("c", "Arcteryx Beta SV pants", 300), w)[0]
    assert filters.matches_terms("リックオウエンス ジオバスケット 42", "geobasket|ジオバスケット")


def test_flaws_lower_condition_and_confidence():
    assert filters.parse_condition("Geobasket 43 heel drag, small stain") == "Flawed"
    base = scoring.baseline([800] * 12)
    clean = scoring.score(L("a", "x", 450, cond="Used"), base, {})
    flawed = scoring.score(L("b", "x", 450, cond="Flawed"), base, {})
    assert flawed["confidence"] < clean["confidence"]


def test_sizes():
    assert filters.norm_sizes("EU 43 / US 10") == {"43", "10"}
    assert filters.norm_sizes("9/10 condition") == set()
    assert filters.norm_sizes("27.5cm") == {"27.5cm"}
    assert filters.size_match({"size": "43", "title": ""}, "42, 43") is True
    assert filters.size_match({"size": "", "title": "Geobasket size 40"}, "42, 43") is False
    assert filters.size_match({"size": "", "title": "Geobasket"}, "42") is None
    assert filters.size_match({"size": "M", "title": ""}, "") is True


def test_import_landed_cost():
    base = scoring.baseline([800] * 12)
    dom = scoring.score(L("a", "x", 400), base, {"resell_platform": "grailed"})
    imp = dict(L("b", "x", 400, platform="Yahoo JP")); imp["import"] = True
    m = scoring.score(imp, base, {"resell_platform": "grailed", "import_ship": 35, "import_duty": 0.15})
    from dealsniper import shipping
    assert m["import_cost"] == pytest.approx(500 * shipping._fx("JPY") + 35 + 60)   # Buyee fee + intl override + duty
    assert m["net_profit"] == pytest.approx(dom["net_profit"] - m["import_cost"])


def test_condition_parsing():
    assert filters.parse_condition("Geobasket brand new deadstock") == "New"
    assert filters.parse_condition("GAT size 42 like new") == "Like new"
    assert filters.parse_condition("whatever", "Gently used") == "Gently used"


# ---------------- parsers (real pages saved 2026-12-11)
def test_parse_grailed_fixture():
    items = sources.parse_grailed(open(os.path.join(FX, "grailed_margiela.html"), errors="ignore").read())
    assert len(items) >= 20
    assert all(i["url"].startswith("https://www.grailed.com/listings/") and i["price"] > 0 for i in items)


def test_parse_poshmark_fixture():
    items = sources.parse_poshmark(open(os.path.join(FX, "poshmark_margiela.html"), errors="ignore").read())
    assert len(items) >= 5 and all(i["url"].startswith("https://poshmark.com/listing/") for i in items)


def test_parse_yahoojp_fixture():
    items = sources.parse_yahoojp(open(os.path.join(FX, "yahoojp_geobasket.html"), errors="ignore").read(), 0.0062)
    assert len(items) >= 10
    it = items[0]
    assert it["url"].startswith("https://auctions.yahoo.co.jp/jp/auction/") and it["comp"] is False and it["import"]
    assert 50 < it["price"] < 2000          # yen converted to dollars


def test_parse_craigslist_fixture():
    items = sources.parse_craigslist(open(os.path.join(FX, "craigslist_brembo.html"), errors="ignore").read(), "newyork")
    assert len(items) == 4
    assert items[0]["price"] == 800 and "Brembo" in items[0]["title"] and items[0]["url"].startswith("https://")


def test_parse_reverb_fixture():
    items = sources.parse_reverb(json.load(open(os.path.join(FX, "reverb_apollo.json"))))
    assert len(items) >= 20 and all(i["url"].startswith("https://reverb.com/item/") for i in items)
    assert any(i["shipping"] is not None for i in items)


def test_parse_ebay_shape():
    data = {"itemSummaries": [{"itemId": "v1|1|0", "title": "Rick Owens Geobasket", "price": {"value": "450.00", "currency": "USD"},
                               "shippingOptions": [{"shippingCost": {"value": "0.00"}}], "itemWebUrl": "https://ebay/1"}]}
    it = sources.parse_ebay(data)[0]
    assert it["price"] == 450 and it["shipping"] == 0


# ---------------- dedupe + end-to-end scan with a fake source
def test_dedupe_cross_posts():
    out = scan.dedupe([L("a", "Rick Owens Geobasket 43", 500), L("a", "Rick Owens Geobasket 43", 500),
                       L("b", "Rick Owens  Geobasket 43!", 500, platform="Poshmark"), L("c", "Rick Owens Geobasket 43", 450)])
    assert [x["id"] for x in out] == ["a", "c"]


def test_scan_dedupes_across_scans_and_alerts_once(tmpdb, monkeypatch):
    from dealsniper import alerts
    sent = []
    monkeypatch.setattr(alerts, "send", lambda w, l, m, v=None: sent.append(l["id"]) or [("t", "ok")])
    wid = tmpdb.save_watch({"name": "GAT", "must_include": "gat", "exclude": "", "sources": {},
                            "resell_platform": "grailed", "ship_out": 14, "min_discount": 0.2,
                            "min_profit": 30, "min_confidence": 0.3})
    w = tmpdb.get_watch(wid)
    comps = [L(f"c{i}", f"Margiela GAT {i}", 380 + i * 5) for i in range(12)]
    r1 = scan.run_watch(w, listings=comps + [L("box", "Margiela GAT box only", 40)])
    assert r1["new_deals"] == [] and r1["rejected"].get("accessory / packaging only") == 1   # first scan: comps only
    assert r1["baseline"]["n"] == 12
    w = tmpdb.get_watch(wid)
    deal = L("d1", "Margiela GAT size 42", 210)
    r2 = scan.run_watch(w, listings=comps + [deal])
    assert [d[0] for d in r2["new_deals"]] == ["Margiela GAT size 42"] and sent == ["d1"]
    r3 = scan.run_watch(tmpdb.get_watch(wid), listings=comps + [deal])          # seen -> no repeat
    assert r3["new_deals"] == [] and sent == ["d1"]
    r4 = scan.run_watch(tmpdb.get_watch(wid), listings=comps + [L("d1", "Margiela GAT size 42", 180)])  # price drop
    assert r4["new_deals"][0][3] == "price drop"
    # size filter: a wrong-size deal never alerts, but still counts toward comps
    tmpdb.save_watch({"sizes": "43"}, wid)
    r5 = scan.run_watch(tmpdb.get_watch(wid), listings=comps + [L("d2", "Margiela GAT size 40", 200)])
    assert r5["new_deals"] == []
    # imports never enter the comp pool
    jp = dict(L("j1", "Margiela GAT 43", 150, platform="Yahoo JP")); jp.update(comp=False, **{"import": True})
    r6 = scan.run_watch(tmpdb.get_watch(wid), listings=comps + [jp])
    with tmpdb.conn() as c:
        assert len(tmpdb.comp_prices(c, wid)) == 14   # 12 comps + d1 + d2, not the import j1


def test_flask_pages(tmpdb):
    import importlib
    import app as appmod
    importlib.reload(appmod)      # seed the starter watches into this test's fresh DB whatever imported `app` before
    c = appmod.app.test_client()
    for p in ["/", "/sources", "/watches/new", "/feed.json", "/healthz", "/search", "/engine"]:
        assert c.get(p).status_code == 200, p
    wid = tmpdb.get_watches()[0]["id"]
    assert c.get(f"/watch/{wid}").status_code == 200
    assert c.get(f"/watch/{wid}?tab=flagged").status_code == 200
    import app as appmod2
    appmod2.start_scan = lambda w: True   # don't hit the network from tests
    r = c.post("/watches/new", data={"name": "Test", "niche": "footwear", "query": "tabi", "must_include": "tabi",
                                     "grailed_paths": "maison-margiela/footwear",
                                     "enabled": "on", "min_discount": "25", "sizes": "42"})
    assert r.status_code == 302
    assert any(w["name"] == "Test" and w["min_discount"] == 0.25 and w["sizes"] == "42" for w in tmpdb.get_watches())


def test_counterfeit_clusters():
    bulk = [dict(L(f"s{i}", f"Arcteryx Alpha SV Gore-Tex Pro Jacket {c}", 250, platform="Poshmark", cond="New with tags"),
                 seller="speedysells") for i, c in enumerate(["Red", "Blue", "Black"])]
    ring = [dict(L(f"r{i}", "Arc'teryx Alpha SV Jacket, two-tone, GORE-TEX hardshell, size L.", 270 + i,
                   platform="Poshmark", cond="Gently used"), seller=f"u{i}") for i in range(3)]
    gen = [dict(L("g", "Arc'teryx Light\u2011Ice\u2011White Alpha SV Gore\u2011Tex Pro", 277, platform="Poshmark"), seller="z")]
    cheap = [dict(L("c", "Arcteryx Alpha SV Jacket Black Medium", 150, platform="Poshmark", cond="New with tags"), seller="b")]
    legit = [dict(L("ok", "Arcteryx Alpha SV 24k black M", 520, cond="Gently used"), seller="real")]
    f = filters.suspect_flags(bulk + ring + gen + cheap + legit, retail=900)
    assert all(x["id"] in f for x in bulk) and "bulk" in f["s0"]
    assert all(x["id"] in f for x in ring) and "templated" in f["r0"]
    assert "non-breaking" in f["g"] and "retail" in f["c"]
    assert "ok" not in f


def test_comp_pool_prefers_resell_platform_and_haircut():
    rows = [{"price": 400, "platform": "Grailed"}] * 8 + [{"price": 700, "platform": "Poshmark"}] * 20
    assert set(scoring.comp_pool(rows, {"resell_platform": "grailed"})) == {400}
    assert len(scoring.comp_pool(rows[:5] + rows[8:], {"resell_platform": "grailed"})) == 25   # too few -> all
    b = scoring.baseline([400] * 10, 0.85)
    assert b["ask_median"] == 400 and b["median"] == 340
