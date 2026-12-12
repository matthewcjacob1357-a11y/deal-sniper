"""Shipping-cost predictor: parcel estimate (EN/JP/KR), real rate tables (Japan Post EMS via Buyee, Korea Post
K-Packet/EMS via Bunjang's partners), destination duty/VAT, the delivery-country page + cookie, and parity:
the estimate and the re-priced flip math show on /, /watch (both tabs), /search, /saved, /feed.json, /api/search."""
import datetime, json, os, re, sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from test_filters_and_search_sort import client, search_app  # noqa: F401  (fixtures)

from dealsniper import scoring, shipping

OLD = datetime.date(2026, 12, 12)
NEW = datetime.date(2027, 3, 1)


@pytest.fixture(autouse=True)
def fixed_fx(monkeypatch):
    monkeypatch.setenv("DS_JPY_USD", "0.0064")
    monkeypatch.setenv("DS_KRW_USD", "0.0007")
    monkeypatch.setenv("DS_EUR_USD", "1.1")


# ---------------------------------------------------------------- parcel estimate
@pytest.mark.parametrize("title,cat", [
    ("Rick Owens leather jacket", "leather jacket"), ("リックオウエンス レザージャケット", "leather jacket"),
    ("릭오웬스 가죽자켓", "leather jacket"), ("ジオバスケット スニーカー", "high-top sneakers"),
    ("마르지엘라 스니커즈", "low-top sneakers"), ("Supreme box logo hoodie", "hoodie"), ("シュプリーム パーカー", "hoodie"),
    ("꼼데가르송 후드", "hoodie"), ("ヨウジヤマモト ワンピース", "dress"), ("Prada nylon backpack", "backpack"),
    ("ルイヴィトン 財布", "wallet"), ("Rick Owens boots", "combat boots"), ("Some random thing", None)])
def test_category_from_title_in_three_languages(title, cat):
    assert shipping.category_of(title) == cat


@pytest.mark.parametrize("title,title_en,cat", [
    ("マルジェラ ジャーマントレーナー 42", "", "low-top sneakers"),             # トレーナー alone = sweatshirt
    ("マルジェラ ジャーマントレーナー 42", "Margiela German Trainer sweatshirt", "low-top sneakers"),   # bad MT
    ("Maison Margiela Replica GAT sneakers", "", "low-top sneakers"), ("Margiela GATs size 43", "", "low-top sneakers"),
    ("Maison Margiela German Army Trainer", "", "low-top sneakers"), ("마르지엘라 독일군", "", "low-top sneakers"),
    ("Rick Owens Geobasket", "", "high-top sneakers"), ("リックオウエンス ラモーンズ", "", "high-top sneakers"),
    ("Maison Margiela Tabi boots", "", "chelsea boots"), ("Margiela Tabi", "", "loafers"), ("Nike Dunk Low", "", "low-top sneakers"),
    ("シュプリーム トレーナー", "", "sweatshirt"), ("Supreme dunk hoodie", "", "hoodie"), ("Margiela replica sweater", "", "knit sweater")])
def test_shoe_model_names_are_footwear(title, title_en, cat):
    assert shipping.parcel({"title": title, "title_en": title_en})["category"] == cat


def test_parcel_weights_are_sane_and_use_translation_then_niche():
    tee = shipping.parcel({"title": "Rick Owens tee"})
    coat = shipping.parcel({"title": "Rick Owens shearling jacket"})
    boots = shipping.parcel({"title": "Rick Owens boots"})
    assert 200 < tee["weight_g"] < 500 < 1500 < boots["weight_g"] < coat["weight_g"] < 3000
    assert shipping.parcel({"title": "謎の商品", "title_en": "Rick Owens hoodie"})["category"] == "hoodie"
    p = shipping.parcel({"title": "謎の商品"}, niche="footwear")
    assert p["category"] == "low-top sneakers" and p["basis"] == "category"
    d = shipping.parcel({"title": "謎の商品"})
    assert d["category"] is None and d["basis"] == "default" and d["weight_g"] == shipping.DEFAULT_WEIGHT + 200


# ---------------------------------------------------------------- rate tables
def test_japan_post_ems_steps_and_table():
    assert shipping.ems_jp_step(0.42) == 0.5 and shipping.ems_jp_step(0.81) == 0.9 and shipping.ems_jp_step(1.3) == 1.5
    assert shipping.ems_jp_step(2.1) == 2.5 and shipping.ems_jp_step(7.2) == 8
    assert shipping.ems_jp_jpy(1.0, 4, OLD) == 5300 and shipping.ems_jp_jpy(1.4, 4, OLD) == 6600   # 1.5 kg step
    assert shipping.ems_jp_jpy(2.0, 3, OLD) == 6700 and shipping.ems_jp_jpy(0.5, 1, OLD) == 1450
    # 2027-02-01 revision: 1 kg steps, new table
    assert shipping.ems_jp_step(0.4, new=True) == 1 and shipping.ems_jp_jpy(1.4, 4, NEW) == 10300
    assert shipping.ems_jp_jpy(1.0, 1, NEW) == 2850 and shipping.ems_jp_jpy(5, 3, NEW) == 14900
    for z in range(1, 6):   # every zone priced, monotonic in weight, dearer after the revision
        prices = [shipping.ems_jp_jpy(kg, z, OLD) for kg in (0.5, 1, 1.5, 2, 3, 5, 8)]
        assert prices == sorted(prices)
        assert shipping.ems_jp_jpy(2, z, NEW) > shipping.ems_jp_jpy(2, z, OLD)


def test_korea_post_tables():
    assert shipping.KPACKET["US"][-1] == (2, 45690)
    assert dict(shipping.EMS_KR["US"])[2] == 68500 and dict(shipping.EMS_KR["US"])[5] == 128500
    for c, t in shipping.EMS_KR.items():
        assert [p for _, p in t] == sorted(p for _, p in t), c


# ---------------------------------------------------------------- routes
def test_yahoo_jp_route_buyee_plus_ems_plus_us_duty():
    l = {"platform": "Yahoo JP", "title": "ジオバスケット スニーカー", "price": 300, "shipping": 6.4}
    q = shipping.quote(l, "US", {"import_duty": 0.15}, on=OLD)
    assert q["origin"] == "jp" and "EMS zone 4" in q["method"] and q["domestic"] == 0   # listing already carries domestic
    assert q["fees"] == pytest.approx(500 * 0.0064)
    assert q["intl"] == pytest.approx(shipping.ems_jp_jpy(q["weight_g"] / 1000, 4, OLD) * 0.0064, abs=0.01)
    assert q["duty"] == 45 and q["tax"] == 0
    assert q["total"] == pytest.approx(q["fees"] + q["intl"] + 45)
    # no shipping on the listing: ¥1,000 domestic for Yahoo, 0 for Rakuma (its prices include it)
    assert shipping.quote({**l, "shipping": None}, "US", on=OLD)["domestic"] == pytest.approx(6.4)
    assert shipping.quote({**l, "platform": "Rakuma", "shipping": None}, "US", on=OLD)["domestic"] == 0


def test_bunjang_route_kpacket_vs_ems_and_volumetric():
    small = shipping.quote({"platform": "Bunjang", "title": "릭오웬스 티셔츠", "price": 100, "shipping": None}, "US")
    big = shipping.quote({"platform": "Bunjang", "title": "릭오웬스 가죽자켓", "price": 500, "shipping": None}, "US")
    assert "K-Packet" in small["method"] and "EMS" in big["method"]
    assert big["chargeable_g"] >= big["weight_g"] and big["chargeable_g"] >= shipping.volumetric_g(big["dims"])
    assert small["domestic"] == pytest.approx(4000 * 0.0007) and small["fees"] == pytest.approx(5000 * 0.0007)
    assert big["total"] > small["total"]


def test_destinations_change_the_estimate():
    l = {"platform": "Yahoo JP", "title": "Rick Owens hoodie", "price": 200, "shipping": 5}
    us, gb, de, au, jp, hk = (shipping.quote(l, c, on=OLD) for c in ("US", "GB", "DE", "AU", "JP", "HK"))
    assert gb["tax"] == pytest.approx(0.20 * (200 + gb["intl"] + gb["duty"]), abs=0.02) and gb["duty"] == 24
    assert de["tax"] > 0 and de["duty"] == 24
    assert au["duty"] == 0 and au["tax"] > 0                     # GST only under AUD 1,000
    assert jp["total"] == 0 and "domestic" in jp["method"]       # already in Japan
    assert hk["duty"] == hk["tax"] == 0 and hk["intl"] < us["intl"]   # free port, nearer EMS zone
    cheap = shipping.quote({**l, "price": 80}, "FR", on=OLD)
    assert cheap["duty"] == pytest.approx(3 * 1.1)                # EU EUR 3 per-item duty under EUR 150
    assert shipping.quote({"platform": "Grailed", "title": "hoodie", "price": 100}, "GB") is None
    assert shipping.quote({"platform": "Grailed", "title": "hoodie", "price": 100}, "US")["total"] == 0


def test_country_normalising_and_options():
    assert shipping.norm_country("uk") == "GB" and shipping.norm_country("xx") == "US" and shipping.norm_country(None) == "US"
    codes = [c for c, _ in shipping.country_options()]
    assert codes[-1] == "ZZ" and {"US", "GB", "DE", "JP", "KR", "AU", "CA"} <= set(codes)


def test_watch_override_and_flip_math_use_the_estimate():
    base = scoring.baseline([800] * 12, 1.0)
    l = {"platform": "Bunjang", "title": "릭오웬스 가죽자켓", "price": 300, "shipping": None, "import": True, "landed": "kr",
         "condition": "Used"}
    auto = scoring.score(l, base, {"resell_platform": "grailed", "import_duty": 0.15})
    q = shipping.quote(l, "US", {"import_duty": 0.15})
    assert auto["import_cost"] == pytest.approx(q["total"]) and auto["ship"]["total"] == pytest.approx(q["total"])
    assert auto["cost"] == pytest.approx(300 + q["total"])      # no $15 default domestic on top for imports
    over = scoring.score(l, base, {"resell_platform": "grailed", "import_duty": 0.15, "import_ship": 10})
    assert over["net_profit"] > auto["net_profit"] and over["ship"]["intl"] == 10


def test_localize_reprices_net_and_score_for_the_visitor():
    base = scoring.baseline([800] * 12, 1.0)
    l = {"platform": "Yahoo JP", "title": "Rick Owens leather jacket", "price": 300, "shipping": 5, "import": True,
         "landed": "jp", "condition": "Used"}
    m = scoring.score(l, base, {"resell_platform": "grailed", "import_duty": 0.15})
    row = {**l, "math": dict(m), "score": m["score"], "watch_id": 1}
    us = shipping.localize([dict(row, math=dict(m))], "US", {1: {"import_duty": 0.15}})[0]
    assert us["math"]["net_profit"] == pytest.approx(m["net_profit"], abs=0.02)   # scan-time US math unchanged
    gb = shipping.localize([dict(row, math=dict(m))], "GB", {1: {"import_duty": 0.15}})[0]
    assert gb["ship"]["country"] == "GB" and gb["math"]["import_cost"] == pytest.approx(gb["ship"]["total"])
    assert gb["math"]["net_profit"] < m["net_profit"] and gb["score"] <= m["score"]
    assert gb["math"]["ship_country"] == "GB"


# ---------------------------------------------------------------- app: page, cookie, parity
def test_shipping_page_sets_cookie_and_header_shows_it(client):
    c, _ = client
    h = c.get("/shipping").get_data(as_text=True)
    assert 'name="country"' in h and "Ship to US" in h and "Japan Post EMS" in h and "K-Packet" in h
    r = c.post("/shipping", data={"country": "GB", "next": "/"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    assert "ds_country=GB" in r.headers["Set-Cookie"]
    h = c.get("/").get_data(as_text=True)
    assert "Ship to GB" in h
    assert c.post("/shipping", data={"country": "GB", "next": "//evil.com"}).headers["Location"].endswith("/shipping")
    c.set_cookie("ds_country", "nonsense")
    assert "Ship to US" in c.get("/").get_data(as_text=True)


@pytest.mark.parametrize("view", ["gallery", "table"])
def test_feed_and_watch_tabs_show_the_estimate(client, view):
    c, db = client
    c.set_cookie("ds_view", view)
    with db.conn() as cx:   # one flagged import so the Flagged tab has one too
        cx.execute("UPDATE listings SET verdict='Needs Review' WHERE id='fx5'")
    for url in ("/", "/watch/1", "/watch/1?tab=flagged"):
        for cc in ("US", "DE"):
            h = c.get(url + ("&" if "?" in url else "?") + "country=" + cc).get_data(as_text=True)
            # right after the item price: "$120 + $48 landed"
            assert re.search(r'>\$[\d,]+ <span class="landed shipest" title="[^"]+">\+ \$[\d,]+ <small>landed → ' + cc, h), (url, cc)
    h = c.get("/?country=DE").get_data(as_text=True)
    assert "ships from US" in h                                  # US marketplaces abroad: not estimated


def test_feed_json_carries_estimate_and_country_adjusted_math(client):
    c, _ = client
    us = c.get("/feed.json").get_json()
    gb = c.get("/feed.json?country=GB").get_json()
    assert us["ship_country"] == "US" and gb["ship_country"] == "GB"
    jp_us = next(d for d in us["deals"] if d["platform"] == "Yahoo JP")
    jp_gb = next(d for d in gb["deals"] if d["platform"] == "Yahoo JP")
    assert jp_us["ship"]["country"] == "US" and jp_gb["ship"]["country"] == "GB"
    assert jp_gb["ship"]["tax"] > 0 and jp_gb["math"]["import_cost"] == pytest.approx(jp_gb["ship"]["total"])
    assert jp_gb["math"]["net_profit"] < jp_us["math"]["net_profit"]
    posh = next(d for d in gb["deals"] if d["platform"] == "Poshmark")
    assert posh["ship"] is None and next(d for d in us["deals"] if d["platform"] == "Poshmark")["ship"]["total"] == 0
    # sorting by net uses the visitor's numbers
    nets = [d["math"]["net_profit"] for d in c.get("/feed.json?country=GB&sort=net&dir=desc").get_json()["deals"]]
    assert nets == sorted(nets, reverse=True)


def test_image_search_page_and_api_show_estimate(search_app):
    c = search_app
    c.set_cookie("ds_country", "AU")
    h = c.post_search().get_data(as_text=True)
    assert len(re.findall(r'>\$[\d,]+ <span class="landed shipest"[^>]*>\+ \$[\d,]+ <small>landed → AU', h)) >= 2   # table + gallery
    j = c.post("/api/search", data={"image_url": "https://img/q.jpg", "hint": "Stone Island jacket", "country": "CA", "live": "1"}).get_json()
    assert j["ship_country"] == "CA"
    by = {r["platform"]: r["ship"] for r in j["results"]}
    assert by["Yahoo JP"]["country"] == "CA" and by["Yahoo JP"]["total"] > 0 and by["Grailed"] is None


def test_saved_page_quotes_api(client):
    c, _ = client
    h = c.get("/saved").get_data(as_text=True)
    assert "api/ship_quote" in h and "querySelector('.pr')" in h and "td:nth-child(3)" in h   # beside the price
    items = [{"platform": "Bunjang", "title": "릭오웬스 후드", "price": 150}, {"platform": "Grailed", "title": "x", "price": 9},
             "junk", {"platform": "Rakuma", "title": "パーカー", "price": "abc"}]
    j = c.post("/api/ship_quote", json={"items": items, "country": "DE"}).get_json()
    assert j["country"] == "DE" and len(j["quotes"]) == 4
    assert j["quotes"][0]["total"] > 0 and "K-Packet" in j["quotes"][0]["note"]
    assert j["quotes"][1] is None and j["quotes"][2] is None and j["quotes"][3]["total"] >= 0
    c.set_cookie("ds_country", "JP")
    assert c.post("/api/ship_quote", json={"items": items[:1]}).get_json()["country"] == "JP"


def test_import_ship_legacy_default_becomes_auto(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "m.db"))
    db._local.c = None
    db.init()
    wid = db.save_watch({"name": "a", "sources": {}})
    assert db.get_watch(wid)["import_ship"] is None
    with db.conn() as c:
        c.execute("UPDATE watches SET import_ship=35 WHERE id=?", (wid,))
        c.execute("DELETE FROM settings WHERE k='mig_import_ship_auto'")
    db.init()
    assert db.get_watch(wid)["import_ship"] is None
    with db.conn() as c:
        c.execute("UPDATE watches SET import_ship=35 WHERE id=?", (wid,))
    db.init()                                                     # runs once: a typed $35 is kept later
    assert db.get_watch(wid)["import_ship"] == 35
