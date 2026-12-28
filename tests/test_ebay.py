"""eBay (official Browse API): parsing of a real-shaped item_summary/search response, the request we send, key
handling, the account-deletion webhook eBay requires before enabling a Production keyset, the one-off starter-watch
migration, and that eBay rows ride the same shipping / size / gender / landed-cost paths as other US sources."""
import hashlib, io, json, os, sys, urllib.error, urllib.parse

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from test_filters_and_search_sort import client, search_app  # noqa: F401  (fixtures)

from dealsniper import facets, scoring, search, seeds, shipping, sources
from dealsniper.fetch import Blocked

# Shape follows developer.ebay.com/api-docs/buy/browse/resources/item_summary/methods/search (ItemSummary).
RESP = {"total": 6, "limit": 100, "itemSummaries": [
    {"itemId": "v1|186000000001|0", "legacyItemId": "186000000001", "title": "Rick Owens Geobasket Black Milk Size 10 US",
     "price": {"value": "420.00", "currency": "USD"}, "conditionId": "3000", "condition": "Pre-owned",
     "buyingOptions": ["FIXED_PRICE", "BEST_OFFER"],
     "shippingOptions": [{"shippingCostType": "FIXED", "shippingCost": {"value": "18.50", "currency": "USD"}},
                         {"shippingCostType": "FIXED", "shippingCost": {"value": "14.00", "currency": "USD"}}],
     "image": {"imageUrl": "https://i.ebayimg.com/images/g/abc/s-l1600.jpg"},
     "itemWebUrl": "https://www.ebay.com/itm/186000000001?hash=item2b&amdata=x",
     "seller": {"username": "grail_seller", "feedbackPercentage": "99.8", "feedbackScore": 812},
     "itemLocation": {"postalCode": "100**", "country": "US", "city": "New York", "stateOrProvince": "NY"},
     "categories": [{"categoryId": "15709", "categoryName": "Athletic Shoes"}, {"categoryId": "93427", "categoryName": "Men's Shoes"}],
     "itemCreationDate": "2026-12-12T18:00:00.000Z"},
    {"itemId": "v1|186000000002|0", "legacyItemId": "186000000002", "title": "Rick Owens DRKSHDW Ramones women's 38",
     "price": {"value": "180.00", "currency": "USD"}, "conditionId": "1000", "buyingOptions": ["FIXED_PRICE"],
     "shippingOptions": [{"shippingCostType": "FIXED", "shippingCost": {"value": "0.00", "currency": "USD"}}],
     "image": {"imageUrl": "https://i.ebayimg.com/images/g/def/s-l1600.webp"}, "itemWebUrl": "https://www.ebay.com/itm/186000000002",
     "itemLocation": {"country": "US"}, "categories": [{"categoryName": "Women's Shoes"}]},
    {"itemId": "v1|186000000003|0", "title": "Rick Owens jacket auction", "price": {"value": "50.00", "currency": "USD"},
     "buyingOptions": ["AUCTION"], "itemLocation": {"country": "US"}},                       # auction-only: dropped
    {"itemId": "v1|186000000004|0", "title": "Rick Owens tee from Japan", "price": {"value": "90.00", "currency": "USD"},
     "buyingOptions": ["FIXED_PRICE"], "itemLocation": {"country": "JP"}},                   # not US-located: dropped
    {"itemId": "v1|186000000005|0", "title": "Rick Owens tee CAD", "price": {"value": "90.00", "currency": "CAD"},
     "buyingOptions": ["FIXED_PRICE"], "itemLocation": {"country": "US"}},                   # not USD: dropped
    {"itemId": "v1|186000000006|0", "title": "Rick Owens Stooges leather jacket M", "price": {"value": "1200.00", "currency": "USD"},
     "buyingOptions": ["AUCTION", "FIXED_PRICE"], "conditionId": "2990",
     "shippingOptions": [{"shippingCostType": "CALCULATED"}], "itemLocation": {"country": "US"},
     "categories": [{"categoryName": "Coats, Jackets & Vests"}]},
]}


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv("EBAY_CLIENT_ID", "test-id")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "test-secret")
    sources._tok.update(t=None, exp=0)
    yield
    sources._tok.update(t=None, exp=0)


@pytest.fixture
def nokeys(monkeypatch):
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)


# ---------------------------------------------------------------- parsing
def test_parse_keeps_us_fixed_price_usd_items_only():
    items = sources.parse_ebay(RESP)
    assert [i["id"] for i in items] == ["ebay-186000000001", "ebay-186000000002", "ebay-186000000006"]
    assert all(i["platform"] == "eBay" and i["currency"] == "USD" and "import" not in i for i in items)


def test_parse_fields():
    a, b, c = sources.parse_ebay(RESP)
    assert a["price"] == 420 and a["shipping"] == 14.0                  # cheapest stated option
    assert b["shipping"] == 0.0 and c["shipping"] is None                # free / calculated at checkout
    assert a["url"] == "https://www.ebay.com/itm/186000000001"           # tracking params stripped
    assert a["image"].endswith("/s-l500.jpg") and b["image"].endswith("/s-l500.webp")
    assert a["condition"] == "Used - good" and b["condition"] == "New with tags" and c["condition"] == "Like new"
    assert a["condition"] in scoring.COND_FACTOR and c["condition"] in scoring.COND_FACTOR
    assert a["seller"] == "grail_seller" and a["location"] == "New York, NY" and b["location"] == "US"
    assert "Men's Shoes" in a["extra"] and "BEST_OFFER" in a["extra"]


def test_parse_legacy_id_fallback_and_empty():
    one = {"itemSummaries": [{"itemId": "v1|42|0", "title": "x", "price": {"value": "10", "currency": "USD"}}]}
    assert sources.parse_ebay(one)[0]["id"] == "ebay-42"
    assert sources.parse_ebay({}) == [] and sources.parse_ebay(None) == []


def test_gender_and_size_conversion_work_on_ebay_rows():
    a, b, c = sources.parse_ebay(RESP)
    assert facets.infer_gender(a) == "mens"          # from the category name
    assert facets.infer_gender(b) == "womens"        # title + category
    assert facets.size_match(a, "EU 43") is True     # US 10 men's from the title = EU 43
    assert facets.size_match(a, "EU 40") is False
    assert "EU" in facets.size_equiv(a)
    assert facets.size_match(c, "M") is True


def test_shipping_and_landed_cost_treat_ebay_as_domestic():
    a, _, c = sources.parse_ebay(RESP)
    assert shipping.origin_of(a) == "us" and scoring.landed_cost(a, {}) == 0.0
    q = shipping.quote(a, "US")
    assert q["total"] == 0.0 and q["weight_g"] > 0
    assert shipping.quote(a, "GB") is None           # a US seller's own international rates are not modelled
    base = scoring.baseline([650, 680, 700, 700, 720, 750, 760, 690, 710, 705])
    w = {"resell_platform": "grailed", "ship_out": 15, "default_ship_in": 15}
    m = scoring.score(a, base, w)
    assert m["cost"] == pytest.approx(420 + 14.0) and m["import_cost"] == 0
    assert scoring.score(c, base, w)["cost"] == pytest.approx(1200 + 15)   # calculated -> the watch's default


# ---------------------------------------------------------------- request
def test_no_keys_is_blocked(nokeys):
    assert not sources.ebay_enabled()
    with pytest.raises(Blocked):
        sources.ebay({"query": "rick owens"}, "")


def test_request_shape_and_brand_filter(keys, monkeypatch):
    seen = {}

    def fake_get(url, headers=None, **kw):
        seen.update(url=url, headers=headers, kw=kw)
        return json.dumps(RESP).encode()
    monkeypatch.setattr(sources, "get", fake_get)
    monkeypatch.setattr(sources, "_ebay_token", lambda timeout=20: "TOKEN")
    out = sources.ebay({"query": "rick owens", "brand": "rick ?owens"}, "", timeout=7)
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(seen["url"]).query)
    assert seen["url"].startswith("https://api.ebay.com/buy/browse/v1/item_summary/search?")
    assert q["q"] == ["rick owens"] and q["category_ids"] == ["11450"] and q["filter"] == ["itemLocationCountry:US"]
    assert q["sort"] == ["newlyListed"] and q["limit"] == ["100"]
    assert seen["headers"]["Authorization"] == "Bearer TOKEN"
    assert seen["headers"]["X-EBAY-C-MARKETPLACE-ID"] == "EBAY_US"
    assert seen["headers"]["X-EBAY-C-ENDUSERCTX"].startswith("contextualLocation=country=US,zip=")
    assert seen["kw"]["timeout"] == 7 and seen["kw"]["check_robots"] is False
    assert len(out) == 3
    assert sources.ebay({"query": "rick owens", "brand": "margiela"}, "") == []
    assert sources.ebay({}, "") == []                 # nothing to search for -> no API call


def test_rejected_keys_raise_blocked(keys, monkeypatch):
    def boom(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))
    monkeypatch.setattr(sources.urllib.request, "urlopen", boom)
    with pytest.raises(Blocked, match="rejected the API keys"):
        sources._ebay_token()


def test_token_is_cached(keys, monkeypatch):
    calls = []

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def ok(req, timeout=None):
        calls.append(req)
        assert req.get_header("Authorization").startswith("Basic ")
        assert b"grant_type=client_credentials" in req.data
        return R(b'{"access_token": "T1", "expires_in": 7200}')
    monkeypatch.setattr(sources.urllib.request, "urlopen", ok)
    assert sources._ebay_token() == "T1" and sources._ebay_token() == "T1" and len(calls) == 1


# ---------------------------------------------------------------- wiring
def test_live_search_and_new_watch_add_ebay_only_with_keys(monkeypatch, nokeys):
    plan = search.plan_live({}, "rick owens geobasket")
    assert "ebay" not in plan["queries"]
    monkeypatch.setenv("EBAY_CLIENT_ID", "x")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "y")
    plan = search.plan_live({}, "rick owens geobasket")
    assert plan["queries"]["ebay"]["query"].lower().startswith("rick owens")
    assert plan["queries"]["ebay"]["brand"]
    assert search.plan_live({}, "black boots")["queries"].get("ebay") is None   # no brand -> too broad
    import app as A
    src = A._sources_from_simple({"grailed_paths": "rick-owens/footwear", "query": "geobasket"})
    assert src["ebay"]["query"].lower() == "rick owens geobasket" and src["ebay"]["brand"]


def test_starter_watches_get_ebay_once_keys_exist(client, monkeypatch, nokeys):
    _, db = client
    assert seeds.add_ebay(db) == 0 and db.get_setting("seeds_v5_ebay") != "1"
    monkeypatch.setenv("EBAY_CLIENT_ID", "x")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "y")
    n = seeds.add_ebay(db)
    starters = [w for w in db.get_watches() if w["name"] in seeds.EBAY_V5]
    assert n == len(starters) > 0
    assert all(w["sources"]["ebay"]["query"] and w["sources"]["ebay"]["brand"] for w in starters)
    assert seeds.add_ebay(db) == 0                    # once only


def test_index_mentions_ebay_status(client, monkeypatch, nokeys):
    c, _ = client
    assert "eBay soon" in c.get("/").get_data(as_text=True)
    monkeypatch.setenv("EBAY_CLIENT_ID", "x")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "y")
    assert "eBay soon" not in c.get("/").get_data(as_text=True)
    assert c.get("/healthz").get_json() == {"ok": True}
    import app as A
    monkeypatch.setattr(A, "ADMIN_PW", "s3cret")
    with c.session_transaction() as s:
        s["admin"] = True
    h = c.get("/healthz").get_json()
    assert h["ebay"] == {"keys": True, "deletion_webhook": bool(os.environ.get("EBAY_VERIFICATION_TOKEN"))}


# ---------------------------------------------------------------- account-deletion webhook
TOKEN = "dealsniper_verification_token_0123456789"
ENDPOINT = "https://deal-sniper.example.com/ebay/account-deletion"


def test_webhook_off_without_token(client, monkeypatch):
    c, _ = client
    monkeypatch.delenv("EBAY_VERIFICATION_TOKEN", raising=False)
    assert c.get("/ebay/account-deletion?challenge_code=abc").status_code == 404


def test_webhook_challenge(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("EBAY_VERIFICATION_TOKEN", TOKEN)
    monkeypatch.setenv("EBAY_DELETION_ENDPOINT", ENDPOINT)
    r = c.get("/ebay/account-deletion?challenge_code=a8628072-3d33-45ee-9004-bee86830a22d")
    assert r.status_code == 200 and r.mimetype == "application/json"
    want = hashlib.sha256(("a8628072-3d33-45ee-9004-bee86830a22d" + TOKEN + ENDPOINT).encode()).hexdigest()
    assert r.get_json() == {"challengeResponse": want}
    assert c.get("/ebay/account-deletion").status_code == 400


def test_webhook_challenge_defaults_to_https_own_url(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("EBAY_VERIFICATION_TOKEN", TOKEN)
    monkeypatch.delenv("EBAY_DELETION_ENDPOINT", raising=False)
    r = c.get("/ebay/account-deletion?challenge_code=x", base_url="http://deal-sniper-8yzt.onrender.com")
    want = hashlib.sha256(("x" + TOKEN + "https://deal-sniper-8yzt.onrender.com/ebay/account-deletion").encode()).hexdigest()
    assert r.get_json()["challengeResponse"] == want


def test_webhook_deletion_blanks_that_seller(client, monkeypatch):
    c, db = client
    monkeypatch.setenv("EBAY_VERIFICATION_TOKEN", TOKEN)
    with db.conn() as cx:
        for lid, plat, seller in (("ebay-1", "eBay", "gone_user"), ("ebay-2", "eBay", "other"), ("g-1", "Grailed", "gone_user")):
            cx.execute("INSERT INTO listings (watch_id, id, platform, title, price, seller) VALUES (1,?,?,?,?,?)",
                       (lid, plat, "t", 10, seller))
    note = {"metadata": {"topic": "MARKETPLACE_ACCOUNT_DELETION", "schemaVersion": "1.0", "deprecated": False},
            "notification": {"notificationId": "n1", "eventDate": "2026-12-12T00:00:00Z", "publishAttemptCount": 1,
                             "data": {"username": "gone_user", "userId": "ma8vp1jySJC", "eiasToken": "nY+sHZ2PrBmdj6wVnY+sEZ2PrA2dj6w"}}}
    monkeypatch.setattr("app.ebay_notify.verify", lambda raw, sig: True)
    r = c.post("/ebay/account-deletion", json=note)
    assert r.status_code == 204
    with db.conn() as cx:
        got = {x["id"]: x["seller"] for x in cx.execute("SELECT id, seller FROM listings WHERE id IN ('ebay-1','ebay-2','g-1')")}
    assert got == {"ebay-1": "", "ebay-2": "other", "g-1": "gone_user"}
    assert c.post("/ebay/account-deletion", data="not json").status_code == 204   # signed but unreadable: still acknowledged
    monkeypatch.setattr("app.ebay_notify.verify", lambda raw, sig: (_ for _ in ()).throw(__import__("dealsniper.ebay_notify", fromlist=["BadSignature"]).BadSignature("no")))
    assert c.post("/ebay/account-deletion", json=note).status_code == 412
