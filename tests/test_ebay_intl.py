"""eBay UK / Germany / France / Italy through the same free Browse API keys: parsing (currency -> USD, seller's stated
US shipping), the requests (one per site, hourly cache, daily call budget), landed cost (stated shipping + US duty, no
double-counted shipping in the flip math, EU single market, home country), and that the rows show the same way on
every surface (/feed.json, Saved quote API, data-l), new watches, live search and the one-off watch migration."""
import json, os, sys, time, urllib.parse

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from test_filters_and_search_sort import client, listing_rec, search_app  # noqa: F401  (fixtures)

from dealsniper import scoring, search, seeds, shipping, sources
from dealsniper.fetch import Blocked

GB = {"itemSummaries": [
    {"itemId": "v1|256000000001|0", "legacyItemId": "256000000001", "title": "Rick Owens Geobasket UK 9 black",
     "price": {"value": "300.00", "currency": "GBP"}, "conditionId": "3000", "buyingOptions": ["FIXED_PRICE"],
     "shippingOptions": [{"shippingCostType": "FIXED", "shippingCost": {"value": "40.00", "currency": "GBP"}},
                         {"shippingCostType": "FIXED", "shippingCost": {"value": "30.00", "currency": "GBP"}}],
     "image": {"imageUrl": "https://i.ebayimg.com/images/g/x/s-l1600.jpg"}, "itemWebUrl": "https://www.ebay.co.uk/itm/256000000001?x=1",
     "seller": {"username": "london_seller"}, "itemLocation": {"country": "GB", "city": "London"},
     "categories": [{"categoryName": "Men's Shoes"}]},
    {"itemId": "v1|256000000002|0", "title": "Rick Owens jacket", "price": {"value": "100.00", "currency": "GBP"},
     "buyingOptions": ["AUCTION"], "itemLocation": {"country": "GB"}},                         # auction-only: dropped
    {"itemId": "v1|256000000003|0", "title": "Rick Owens tee (ships from China)", "price": {"value": "20.00", "currency": "GBP"},
     "buyingOptions": ["FIXED_PRICE"], "itemLocation": {"country": "CN"}},                     # not located in GB: dropped
    {"itemId": "v1|256000000004|0", "legacyItemId": "256000000004", "title": "Rick Owens Stooges leather jacket 50",
     "price": {"value": "900.00", "currency": "GBP"}, "buyingOptions": ["BEST_OFFER", "FIXED_PRICE"],
     "shippingOptions": [{"shippingCostType": "CALCULATED"}], "itemLocation": {"country": "GB"}},
]}
DE = {"itemSummaries": [
    {"itemId": "v1|116000000001|0", "legacyItemId": "116000000001", "title": "Rick Owens Ramones Gr. 43",
     "price": {"value": "200.00", "currency": "EUR"}, "buyingOptions": ["FIXED_PRICE"],
     "shippingOptions": [{"shippingCostType": "FIXED", "shippingCost": {"value": "25.00", "currency": "EUR"}}],
     "itemLocation": {"country": "DE", "city": "Berlin"}},
]}


@pytest.fixture(autouse=True)
def fixed_fx(monkeypatch):
    monkeypatch.setenv("DS_GBP_USD", "1.25")
    monkeypatch.setenv("DS_EUR_USD", "1.1")
    sources._intl_cache.clear()
    sources._calls.update(day="", n=0)
    yield
    sources._intl_cache.clear()


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("EBAY_CLIENT_ID", "x")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "y")
    monkeypatch.setattr(sources, "_ebay_token", lambda timeout=20: "TOKEN")


@pytest.fixture
def nokeys(monkeypatch):
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)


# ---------------------------------------------------------------- parsing
def test_parse_converts_to_usd_and_keeps_local_items():
    a, b = sources.parse_ebay_intl(GB, "GB")
    assert (a["platform"], a["id"], a["price"], a["shipping"]) == ("eBay UK", "ebaygb-256000000001", 375.0, 37.5)
    assert b["id"] == "ebaygb-256000000004" and b["price"] == 1125.0 and b["shipping"] is None
    assert a["import"] is True and a["comp"] is False and a["landed"] == "gb" and a["currency"] == "USD"
    assert a["url"] == "https://www.ebay.co.uk/itm/256000000001" and a["image"].endswith("/s-l500.jpg")
    assert "GBP 300.00" in a["extra"] and a["location"] == "London, GB" and a["condition"] == "Used - good"
    d = sources.parse_ebay_intl(DE, "DE")[0]
    assert (d["platform"], d["price"], d["shipping"]) == ("eBay DE", 220.0, 27.5)
    assert sources.REGION["eBay UK"] == "UK" and sources.REGION["eBay DE"] == "DE"


# ---------------------------------------------------------------- requests
def _fake(monkeypatch, pages, seen, fail=()):
    def get(url, headers=None, **kw):
        site = headers["X-EBAY-C-MARKETPLACE-ID"][5:]
        seen.append((site, url, headers, kw))
        if site in fail:
            raise TimeoutError("slow")
        return json.dumps(pages.get(site, {})).encode()
    monkeypatch.setattr(sources, "get", get)


def test_one_call_per_site_with_filters(keys, monkeypatch):
    seen = []
    _fake(monkeypatch, {"GB": GB, "DE": DE}, seen)
    out = sources.ebay_intl({"query": "rick owens", "brand": "rick ?owens"}, "")
    assert [s for s, *_ in seen] == ["GB", "DE", "FR", "IT"]
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(seen[0][1]).query)
    assert q["filter"] == ["itemLocationCountry:GB,deliveryCountry:US"] and q["limit"] == ["50"]
    assert q["category_ids"] == ["11450"] and q["sort"] == ["newlyListed"]
    h = seen[0][2]
    assert h["Authorization"] == "Bearer TOKEN" and h["X-EBAY-C-ENDUSERCTX"].startswith("contextualLocation=country=US")
    assert seen[0][3]["check_robots"] is False
    assert {l["platform"] for l in out} == {"eBay UK", "eBay DE"} and len(out) == 3
    assert sources.ebay_intl({"query": "rick owens", "brand": "margiela"}, "") == []   # cached, brand-filtered
    assert len(seen) == 4


def test_results_cached_about_an_hour(keys, monkeypatch):
    seen = []
    _fake(monkeypatch, {"GB": GB}, seen)
    p = {"query": "rick owens", "sites": ["GB"]}
    assert len(sources.ebay_intl(p, "")) == 2 and len(sources.ebay_intl(p, "")) == 2
    assert len(seen) == 1
    for k in sources._intl_cache:
        sources._intl_cache[k] = (time.time() - sources.EBAY_INTL_TTL - 1, sources._intl_cache[k][1])
    sources.ebay_intl(p, "")
    assert len(seen) == 2


def test_one_site_failing_keeps_the_others(keys, monkeypatch):
    seen = []
    _fake(monkeypatch, {"GB": GB, "DE": DE}, seen, fail=("GB",))
    out = sources.ebay_intl({"query": "rick owens", "sites": ["GB", "DE"]}, "")
    assert [l["platform"] for l in out] == ["eBay DE"]
    sources._intl_cache.clear()
    with pytest.raises(RuntimeError):
        sources.ebay_intl({"query": "rick owens", "sites": ["GB"]}, "")


def test_daily_call_budget_stops_international_calls(keys, monkeypatch):
    seen = []
    _fake(monkeypatch, {"GB": GB}, seen)
    sources._calls.update(day=time.strftime("%Y-%m-%d", time.gmtime()), n=sources.EBAY_DAILY_CAP)
    with pytest.raises(RuntimeError, match="budget"):
        sources.ebay_intl({"query": "rick owens", "sites": ["GB"]}, "")
    assert seen == []


def test_needs_keys_and_a_query(nokeys, monkeypatch):
    with pytest.raises(Blocked):
        sources.ebay_intl({"query": "x"}, "")
    monkeypatch.setenv("EBAY_CLIENT_ID", "x")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "y")
    assert sources.ebay_intl({}, "") == []


# ---------------------------------------------------------------- landed cost
def test_landed_cost_uses_sellers_stated_shipping_plus_us_duty():
    a, b = sources.parse_ebay_intl(GB, "GB")
    q = shipping.quote(a, "US")
    assert q["origin"] == "gb" and q["intl"] == 37.5 and "stated" in q["method"]
    assert q["duty"] == pytest.approx(0.125 * 375, abs=0.01) and q["tax"] == 0
    assert q["total"] == pytest.approx(37.5 + q["duty"] + q["handling"])
    qb = shipping.quote(b, "US")                                     # no stated price -> weight-based estimate
    assert qb["intl"] > 20 and "estimated" in qb["method"]
    assert shipping.quote(a, "GB")["total"] == 0                     # bought at home
    d = sources.parse_ebay_intl(DE, "DE")[0]
    fr = shipping.quote(d, "FR")                                     # EU single market: no customs
    assert fr["duty"] == fr["tax"] == 0 and 0 < fr["intl"] < 40
    au = shipping.quote(d, "AU")
    assert au["tax"] > 0 and au["intl"] > fr["intl"]


def test_flip_math_does_not_count_shipping_twice():
    a = sources.parse_ebay_intl(GB, "GB")[0]
    base = scoring.baseline([650, 680, 700, 700, 720, 750, 760, 690, 710, 705])
    m = scoring.score(a, base, {"resell_platform": "grailed", "ship_out": 15, "default_ship_in": 15})
    q = shipping.quote(a, "US")
    assert m["cost"] == pytest.approx(375 + q["total"]) and m["import_cost"] == pytest.approx(q["total"])
    assert scoring.landed_cost(a, {}) == pytest.approx(q["total"])


def test_db_rows_know_their_origin_from_the_platform_name():
    row = {"platform": "eBay IT", "title": "Rick Owens jacket", "price": 500, "shipping": 30.0}   # no 'landed' key
    assert shipping.origin_of(row) == "it" and shipping.quote(row, "US")["intl"] == 30.0


# ---------------------------------------------------------------- surfaces
def _add_uk_row(db):
    now = time.time()
    rec = {**listing_rec(1, 50, "Rick Owens Geobasket UK 9", 375, "eBay UK", "UK 9"), "first_seen": now, "last_seen": now,
           "shipping": 37.5}
    with db.conn() as c:
        c.execute(f"INSERT INTO listings ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))


def test_feed_json_and_saved_quote_api(client):
    c, db = client
    _add_uk_row(db)
    d = next(x for x in c.get("/feed.json").get_json()["deals"] if x["platform"] == "eBay UK")
    assert d["ship"]["origin"] == "gb" and d["ship"]["intl"] == 37.5 and d["ship"]["duty"] > 0
    assert d["math"]["import_cost"] == pytest.approx(d["ship"]["total"])
    home = next(x for x in c.get("/feed.json?country=GB").get_json()["deals"] if x["platform"] == "eBay UK")
    assert home["ship"]["total"] == 0
    h = c.get("/").get_data(as_text=True)
    import html as _html
    h = _html.unescape(h)
    assert '"platform":"eBay UK"' in h and '"ship":37.5' in h          # data-l carries the stated shipping to Saved
    assert "eBay UK · UK" in h                                         # region badge
    j = c.post("/api/ship_quote", json={"items": [{"platform": "eBay UK", "title": "Rick Owens Geobasket", "price": 375,
                                                   "ship": 37.5}], "country": "US"}).get_json()
    assert j["quotes"][0]["intl"] == 37.5 and "stated" in j["quotes"][0]["note"]
    assert "ship:l.ship" in c.get("/saved").get_data(as_text=True)


def test_new_watch_live_search_and_migration(client, monkeypatch, nokeys):
    _, db = client
    assert "ebay_intl" not in search.plan_live({}, "rick owens geobasket")["queries"]
    assert seeds.add_ebay_intl(db) == 0 and db.get_setting("seeds_v6_ebay_intl") != "1"
    monkeypatch.setenv("EBAY_CLIENT_ID", "x")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "y")
    q = search.plan_live({}, "rick owens geobasket")["queries"]
    assert q["ebay_intl"] == q["ebay"]
    import app as A
    src = A._sources_from_simple({"grailed_paths": "rick-owens/footwear", "query": "geobasket"})
    assert src["ebay_intl"] == src["ebay"]
    seeds.add_ebay(db)
    n = seeds.add_ebay_intl(db)
    with_ebay = [w for w in db.get_watches() if "ebay" in (w["sources"] or {})]
    assert n == len(with_ebay) > 0
    assert all(w["sources"]["ebay_intl"]["query"] == w["sources"]["ebay"]["query"] for w in with_ebay)
    assert seeds.add_ebay_intl(db) == 0
    assert "ebay_intl" in sources.FASHION_SOURCES and "ebay_intl" in sources.STATUS
