"""Browser extension: /api/appraise (one listing scored from its name, price and address) and the popup's helpers."""
import json, os, re, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

import conftest
from dealsniper import appraise, authenticity
from test_filters_and_search_sort import client  # noqa: F401

EXT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "extension")


def add(db, wid, titles_prices, platform="Grailed", url="https://www.grailed.com/listings/{}", **over):
    now = time.time()
    with db.conn() as c:
        for i, (t, p) in enumerate(titles_prices):
            n = 1000 * wid + i
            rec = {"watch_id": wid, "id": f"{platform}-{n}", "platform": platform, "title": t, "title_en": t, "price": p, "url": url.format(n),
                   "comp": 1, "ok": 1, "verdict": authenticity.VERIFIED, "auth_score": 90, "reasons": "[]", "reason": "",
                   "first_seen": now, "last_seen": now, **over}
            c.execute(f"INSERT INTO listings ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))


def wid_of(db, part):
    return next(w["id"] for w in db.get_watches() if part in w["name"])


@pytest.fixture
def geo(client):
    c, db = client
    with db.conn() as k:
        k.execute("DELETE FROM listings")
    w = wid_of(db, "Geobasket")
    add(db, w, [("Rick Owens Geobasket black", p) for p in (580, 600, 590, 610, 620, 600, 605, 595, 615, 600)])
    return c, db, w


def ask(c, **j):
    r = c.post("/api/appraise", json={"title": "Rick Owens Geobasket Milk", "price": "250", "condition": "Used",
                                      "url": "https://www.depop.com/products/x/", **j})
    return r.status_code, r.get_json()


def test_good_fair_and_overpriced_against_a_watch(geo):
    c, _, w = geo
    s, r = ask(c)
    assert s == 200 and r["code"] == "good" and r["basis"] == "watch" and r["watch"]["id"] == w and r["platform"] == "Depop"
    assert r["comps"] == 10 and r["math"]["market"] == pytest.approx(510)     # median 600 x 0.85 asking-to-sale
    m = r["math"]
    assert m["net_profit"] == pytest.approx(m["market"] - m["fees"] - m["ship_out"] - m["cost"], abs=0.02)
    assert ask(c, price="520")[1]["code"] == "fair"
    over = ask(c, price="$1,900.00")[1]
    assert over["code"] == "over" and over["price"] == 1900 and over["score"] == 0


def test_shipping_and_currency(geo, monkeypatch):
    c, _, _ = geo
    monkeypatch.setenv("DS_GBP_USD", "1.25")
    monkeypatch.setenv("DS_JPY_USD", "0.0065")
    free, unknown = ask(c, shipping="0")[1], ask(c)[1]
    assert free["math"]["cost"] == 250 and unknown["math"]["cost"] > 250
    gb = ask(c, price="200", currency="GBP", shipping="20")[1]
    assert gb["price"] == 250 and gb["asked"] == {"price": 200, "currency": "GBP"}
    assert gb["math"]["import_cost"] > 25 and gb["math"]["cost"] == pytest.approx(250 + gb["math"]["import_cost"])    # £20 post + duty, once
    monkeypatch.setattr(appraise.product_import, "to_usd", lambda amount, cur: (amount * 0.65, 0.65))
    assert any("aren't included" in n for n in ask(c, currency="AUD")[1]["notes"])
    jp = ask(c, title="リックオウエンス ジオバスケット", price="38,000", currency="JPY", url="https://auctions.yahoo.co.jp/jp/auction/x1")[1]
    assert jp["basis"] == "watch" and jp["math"]["import_cost"] > 20 and any("current bid" in n for n in jp["notes"])


def test_replica_wording_is_flagged(geo):
    c, _, _ = geo
    r = ask(c, title="Rick Owens Geobasket 1:1 replica")[1]
    assert r["code"] == "fake" and r["auth"]["verdict"] == authenticity.QUARANTINE


def test_accessory_gets_no_deal_score(geo):
    c, _, _ = geo
    r = ask(c, title="Rick Owens Geobasket box only", price="40")[1]
    assert r["code"] == "skip" and r["score"] is None


def test_listing_never_prices_itself_and_reuses_the_stored_photo_check(geo):
    c, db, w = geo
    with db.conn() as k:
        k.execute("UPDATE listings SET verdict=?, auth_score=20, reasons=? WHERE id=?",
                  (authenticity.QUARANTINE, json.dumps([{"signal": "S1", "label": "Photo reused by 3 other sellers", "impact": -50}]), f"Grailed-{1000 * w}"))
    r = ask(c, url=f"https://www.grailed.com/listings/{1000 * w}-rick-owens-geobasket")[1]
    assert r["comps"] == 9 and r["code"] == "fake" and r["auth"]["photo_checked"]
    assert r["auth"]["reasons"][0]["label"].startswith("Photo reused")


def test_rough_estimate_from_similar_listings(geo):
    c, db, w = geo
    other = {"comp": 0, "ok": 0, "verdict": authenticity.NOISE, "reason": "not the item"}
    names = [("Rick Owens Dust Bauhaus cardigan", p) for p in (300, 310, 320, 330, 340)]
    add(db, w + 100, names, **other)
    item = {"title": "Rick Owens Bauhaus cardigan dust size M", "price": "100"}
    r = ask(c, **item)[1]
    assert r["basis"] == "similar" and r["comps"] == 5 and any("Rough estimate" in n for n in r["notes"])
    assert ask(c, title="Rick Owens Bauhaus boots", price="100")[1]["code"] == "unknown"       # other garment
    with db.conn() as k:     # one looks fake -> 4 left, too few to price from
        k.execute("UPDATE listings SET reasons=? WHERE id=?", (json.dumps([{"signal": "S2", "label": "x", "impact": -35}]), f"Grailed-{1000 * (w + 100)}"))
    assert ask(c, **item)[1]["code"] == "unknown"


def test_unknown_item_says_so(geo):
    c, _, _ = geo
    r = ask(c, title="Zzyx Atelier tunic", price="90")[1]
    assert r["code"] == "unknown" and r["math"] == {} and r["comps"] == 0


@pytest.mark.parametrize("bad", [{"title": ""}, {"title": ["x"]}, {"price": "free"}, {"price": 0}, {"currency": "$$$"}, {"price": "9" * 400}])
def test_bad_input_is_a_400(geo, bad):
    c, _, _ = geo
    s, r = ask(c, **bad)
    assert s == 400 and r["error"]


def test_needs_no_csrf_token_stores_nothing_and_is_rate_limited(geo, monkeypatch):
    c, db, _ = geo
    monkeypatch.setattr(conftest, "CSRF_INJECT", False)
    import app as A
    count = lambda: db.conn().execute("SELECT COUNT(*) AS n FROM listings").fetchone()["n"]
    n = count()
    assert ask(c)[0] == 200 and count() == n
    assert c.post("/api/appraise", data="x" * 9000, content_type="application/json").status_code == 400
    assert c.post("/api/appraise", json=[1]).status_code == 400
    monkeypatch.setitem(A.LIMITS, "appraise", (1, 3600))
    assert ask(c)[0] == 429


@pytest.mark.parametrize("url,want", [
    ("https://www.grailed.com/listings/123-rick-owens?x=1", "https://www.grailed.com/listings/123"),
    ("https://poshmark.com/listing/Rick-Owens-Geo-65a1b2c3d4e5f60718293a4b", "https://poshmark.com/listing/65a1b2c3d4e5f60718293a4b"),
    ("https://www.ebay.com/itm/some-title/1234567890?hash=1", "https://www.ebay.com/itm/1234567890"),
    ("https://www.ebay.co.uk/itm/1234567890?x=1", "https://www.ebay.co.uk/itm/1234567890"),
    ("https://shop.example/products/a?variant=2#x", "https://shop.example/products/a")])
def test_stored_url(url, want):
    assert appraise.stored_url(url) == want


def test_extension_never_reads_pages():
    m = json.load(open(os.path.join(EXT, "manifest.json")))
    server = re.search(r'"(https://[^"]+)"', open(os.path.join(EXT, "config.js")).read()).group(1)
    assert m["permissions"] == ["activeTab"] and "content_scripts" not in m and m["host_permissions"] == [server + "/*"]


def test_popup_helpers():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    titles = {"(2) Rick Owens Geobasket | Grailed": "Rick Owens Geobasket", "Rick Owens Geobasket for sale | eBay": "Rick Owens Geobasket",
              "Stone Island Jacket - Depop": "Stone Island Jacket", "Off-White Tee": "Off-White Tee",
              "Prada America's Cup | Vinted": "Prada America's Cup", "Plain title": "Plain title"}
    urls = {"https://www.vinted.co.uk/items/1": "GBP", "https://www.vinted.fr/items/1": "EUR", "https://item.fril.jp/a": "JPY",
            "https://www.grailed.com/listings/1": "USD", "chrome://newtab/": "USD"}
    js = (f"import {{cleanTitle,cleanUrl,guessCurrency}} from {json.dumps('file://' + os.path.join(EXT, 'listing.js'))};"
          f"console.log(JSON.stringify([{json.dumps(list(titles))}.map(cleanTitle),{json.dumps(list(urls))}.map(guessCurrency),"
          "cleanUrl('https://a.com/b?token=1#c'),cleanUrl('chrome://newtab/')]))")
    out = json.loads(subprocess.run([node, "--input-type=module", "-e", js], capture_output=True, text=True, check=True).stdout)
    assert out == [list(titles.values()), list(urls.values()), "https://a.com/b", ""]
