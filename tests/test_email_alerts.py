"""Saved-search emails -> scored listings: reading the layouts, link clean-up, the ingest key, scan matching, pages.
The eBay layout mirrors a real eBay item email (links to /itm/, price outside the link, cut-off titles); the other
layouts are made up, because no sample alert from those sites was available. No network."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

import conftest
from dealsniper import email_alerts as ea, scan, sources

SECRET = "u=owner-token-123"


@pytest.fixture(autouse=True)
def tmpdb(tmp_path, monkeypatch):
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    db._local.c = None
    db.init()
    monkeypatch.setattr(sources, "fx_usd", lambda c: {"EUR": 1.1, "GBP": 1.3}.get(c, 1.0))
    monkeypatch.setattr(ea, "resolve", None)          # nothing here may follow a link unless the test passes a resolver
    yield db
    db._local.c = None


def none(site, url, deadline):
    return None


def ebay_card(iid, title, price, cut=True):
    u = f"https://www.ebay.com/itm/{iid}?mkevt=1&bu=458951&trkId=abc"
    short = title[:28] + "..." if cut else title
    return (f'<div class="card"><div><a href="{u}"><img src="https://svcs.ebay.com/render?tag={iid}" alt="{title}"></a></div>'
            f'<div><h3><a href="{u}">{short}</a></h3><p>{price}</p><a href="https://www.ebay.com/usr/seller1">seller1</a></div></div>')


EBAY = ("<html><body><h1>New matches from $199.00 for you</h1>"
        + ebay_card(266286599493, "Rick Owens Geobasket High Top Sneakers Black Size 43", "$419.99")
        + ebay_card(374579066757, "Rick Owens DRKSHDW Ramones Low Canvas Milk 42", "$1,150.00")
        + "<h2>Use your coupon to get $5.00 off!</h2></body></html>")


def tracked(n, brand, name, price, extra=""):
    t = f"https://click.vestiairecollective.com/ls/{n}?{SECRET}"
    return (f'<td><table><tr><td><a href="{t}"><img src="https://images.vestiairecollective.com/p/{n}.jpg?w=300&{SECRET}" width="250"></a></td></tr>'
            f'<tr><td><a href="{t}-t"><b>{brand}</b></a></td></tr><tr><td><a href="{t}-n">{name}</a></td></tr>'
            f'<tr><td>Size: 48 IT</td></tr><tr><td>Very good condition</td></tr><tr><td>{price}</td></tr>{extra}</table></td>')


VEST = ("<html><body><table><tr>" + tracked(1, "Yohji Yamamoto", "Wool coat", "<s>€900</s> <span>€</span><span>450,00</span>")
        + tracked(2, "Bottega Veneta", "Leather jacket", "$1,200", "<tr><td>Shipping</td></tr><tr><td>$25</td></tr><tr><td>or 4 payments of $300</td></tr>")
        + "</tr></table></body></html>")


# ------------------------------------------------------------------ reading
def test_ebay_layout():
    got, unpriced = ea.listings_from("ebay", EBAY, resolver=none)
    by = {l["id"]: l for l in got}
    assert set(by) == {"ebay-266286599493", "ebay-374579066757"} and unpriced == 0
    a = by["ebay-266286599493"]
    assert a["title"] == "Rick Owens Geobasket High Top Sneakers Black Size 43"    # full name from the photo text
    assert a["price"] == 419.99 and a["url"] == "https://www.ebay.com/itm/266286599493"
    assert a["image"] == "" and a["comp"] is False and a["platform"] == "eBay"     # that photo only works with its tag
    assert by["ebay-374579066757"]["price"] == 1150.0


def test_tracked_two_column_layout_leaks_nothing():
    got, _ = ea.listings_from("vestiaire", VEST, resolver=none)
    assert [(l["title"], l["price"]) for l in sorted(got, key=lambda l: l["price"])] == [
        ("Yohji Yamamoto Wool coat", 495.0), ("Bottega Veneta Leather jacket", 1200.0)]
    for l in got:
        assert l["size"] == "48 IT" and l["condition"] == "Gently used"
        assert l["image"].startswith("https://images.vestiairecollective.com/p/") and l["image"].endswith("?w=300")
        assert l["url"].startswith("https://www.vestiairecollective.com/search/?q=")
    assert "owner-token" not in json.dumps(got) and "click." not in json.dumps(got)


def test_tracked_link_resolves_to_listing():
    def res(site, url, deadline):
        n = url.split("/ls/")[1][0]
        return ea.listing_link(site, f"https://www.vestiairecollective.com/men-clothing/coats/yohji/black-wool-coat-1234567{n}.shtml?utm=x")
    got, _ = ea.listings_from("vestiaire", VEST, resolver=res)
    assert {l["id"] for l in got} == {"vestiaire-12345671", "vestiaire-12345672"}
    assert got[0]["url"].endswith(".shtml") and "utm" not in got[0]["url"]


def test_whole_card_in_one_link_and_openly_embedded_url():
    t = "https://track.example.net/c?u=https%3A%2F%2Fwww.therealreal.com%2Fproducts%2Fmen%2Fclothing%2Fjackets%2Facne-studios-leather-jacket-abc12&id=9"
    html = f'<body><a href="{t}"><img src="https://cdn.therealreal.com/a.jpg"><p>Acne Studios</p><p>Leather Jacket</p><p>Est. Retail $1,800.00</p><p>$395.00</p></a></body>'
    (l,), _ = ea.listings_from("therealreal", html, resolver=none)
    assert l["title"] == "Acne Studios Leather Jacket" and l["price"] == 395.0
    assert l["url"] == "https://www.therealreal.com/products/men/clothing/jackets/acne-studios-leather-jacket-abc12"


def test_email_without_prices_is_counted_not_guessed():
    html = "".join(f'<a href="https://www.depop.com/products/shop-prada-loafers-{i}/"><img src="https://x.depop.com/{i}.jpg"></a>' for i in range(3))
    assert ea.listings_from("depop", html, resolver=none) == ([], 3)
    for junk in ("", "<p>hello</p>", "<table><tr><td>$50", None):
        assert ea.listings_from("depop", junk, resolver=none)[0] == []


@pytest.mark.parametrize("text,want", [
    ("$1,234.50", [(1234.5, "USD")]), ("1.234,50 €", [(1234.5, "EUR")]), ("£95", [(95.0, "GBP")]), ("US $80.00", [(80.0, "USD")]),
    ("Was $500 now $350", [(350.0, "USD")]), ("Save $50", []), ("$20 off", []), ("Free shipping over $100", []),
    ("or 4 payments of $88", []), ("AU $90", []), ("1 200 €", [(1200.0, "EUR")]), ("CA$100", [(100.0, "CAD")])])
def test_prices(text, want):
    assert ea.prices(text) == want


@pytest.mark.parametrize("site,url,lid", [
    ("mercari", "https://www.mercari.com/us/item/m12345678901/?ref=x", "mercari-m12345678901"),
    ("vinted", "https://www.vinted.co.uk/items/4455667788-prada-coat?r=1", "vinted-4455667788"),
    ("poshmark", "https://poshmark.com/listing/Rick-Owens-Ramones-5f1e2d3c4b5a69788796a5b4", "poshmark-5f1e2d3c4b5a69788796a5b4"),
    ("grailed", "https://www.grailed.com/listings/778899-rick-owens", "grailed-778899"),
    ("ebay", "https://www.ebay.com.evil.example/itm/266286599493", None),
    ("ebay", "https://evil.example/www.ebay.com/itm/266286599493", None), ("ebay", "javascript:alert(1)", None)])
def test_listing_links(site, url, lid):
    hit = ea.listing_link(site, url)
    assert (hit and hit[0]) == lid and (not hit or "?" not in hit[1])


# ------------------------------------------------------------------ following click links
class Resp:
    def __init__(self, status, loc=None):
        self.status, self.headers = status, {"Location": loc} if loc else {}

    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_resolve_stops_before_the_marketplace(monkeypatch):
    from dealsniper.email_alerts import _embedded  # noqa: F401
    import importlib
    monkeypatch.undo()
    real = importlib.reload(ea).resolve
    monkeypatch.setattr(ea, "require_public_url", lambda u: None)
    monkeypatch.setattr(ea, "robots_ok", lambda u: "blocked" not in u)
    seen, hops = [], {"https://click.mercari.com/a": "https://t.example.net/b", "https://t.example.net/b": "https://www.mercari.com/us/item/m777/?x=1",
                      "https://t.example.net/home": "https://www.mercari.com/"}

    def open_(req, timeout):
        seen.append(req.full_url)
        return Resp(302, hops[req.full_url])
    end = time.time() + 5
    assert real("mercari", "https://click.mercari.com/a", end, open_) == ("mercari-m777", "https://www.mercari.com/us/item/m777/")
    assert real("mercari", "https://t.example.net/home", end, open_) is None
    assert real("mercari", "https://blocked.example/x", end, open_) is None       # robots.txt says no
    assert real("mercari", "https://click.mercari.com/a", time.time() - 1, open_) is None
    assert all("www.mercari.com" not in u for u in seen) and len(seen) == 3


# ------------------------------------------------------------------ storing and matching
def msg(**k):
    return {"id": "m1", "from": "eBay <ebay@reply.ebay.com>", "subject": "New matches for rick owens", "date": time.time() - 60, "html": EBAY, **k}


def test_ingest_dedupes_and_ignores_other_mail():
    assert ea.ingest(msg(), resolver=none)["listings"] == 2
    assert ea.ingest(msg(), resolver=none)["status"] == "duplicate"
    assert ea.ingest(msg(id="m2", **{"from": "x@ebay.com.evil.example"}), resolver=none)["status"] == "ignored"
    assert ea.ingest(msg(id="m3", subject="Your order has shipped"), resolver=none)["status"] == "ignored"
    assert len(ea.recent_log()) == 1 and len(ea.recent_items()) == 2


def test_items_expire():
    ea.ingest(msg(date=time.time() - 6 * 86400), resolver=none)
    assert ea.recent_items() == []


def geo(**k):
    return {"name": "Rick Owens Geobasket", "niche": "footwear", "query": "geobasket", "must_include": "geobasket|ジオバスケット",
            "sources": {"grailed": {"paths": ["rick-owens/footwear"]}}, "resell_platform": "grailed", "ship_out": 15,
            "market_override": 900, "min_discount": 0.2, "min_profit": 25, "min_confidence": 0.3, "enabled": 1, **k}


def test_watch_takes_only_its_brand_and_item():
    ea.ingest(msg(), resolver=none)
    assert [l["id"] for l in ea.for_watch(geo())] == ["ebay-266286599493"]
    assert ea.for_watch(geo(name="Prada", sources={"grailed": {"paths": ["prada/footwear"]}})) == []
    assert ea.for_watch(geo(sources={"secondstreet": {"query": "x", "brand": "rick ?owens"}}))
    assert ea.for_watch({"name": "anything", "sources": {}, "must_include": ""}) == []


def test_scan_scores_email_listing_and_every_page_shows_it(monkeypatch, tmpdb):
    import app
    ea.ingest(msg(html=EBAY.replace("https://svcs.ebay.com/render?tag=266286599493", "https://i.ebayimg.com/a.jpg")), resolver=none)
    wid = tmpdb.save_watch(geo(created_by="t"))
    w = tmpdb.get_watch(wid)
    monkeypatch.setattr(scan, "SOURCES", {"grailed": lambda p, q: []})
    got, status = scan.fetch_all(w)
    assert status["email alerts"] == "ok (1)"
    monkeypatch.setattr(scan, "attach_features", lambda ls, **k: 0)
    r = scan.run_watch(w, send_alerts=False)
    assert r["scored"] == 1
    d = scan.top_deals(wid)[0]
    assert d["location"] == ea.LOCATION and d["comp"] == 0 and d["math"]["net_profit"] > 0
    c = app.app.test_client()
    for path in ("/", f"/watch/{wid}"):
        assert c.get(path).get_data(as_text=True).count(">email alert</span>") == 2, path     # gallery + table
    assert '&#34;via&#34;:&#34;email&#34;' in c.get("/").get_data(as_text=True)               # what Saved keeps
    assert c.get("/feed.json").get_json()["deals"][0]["location"] == ea.LOCATION
    html = c.post("/search", data={"hint": "rick owens geobasket", "mode": "indexed"}).get_data(as_text=True)
    assert html.count(">email alert</span>") == 2
    assert c.post("/api/search", json={"hint": "rick owens geobasket"}).get_json()["results"][0]["location"] == ea.LOCATION
    assert "email alert" in c.get("/saved").get_data(as_text=True)


# ------------------------------------------------------------------ web
def test_ingest_needs_the_key_but_no_session(monkeypatch):
    import app
    monkeypatch.setattr(conftest, "CSRF_INJECT", False)
    c, url = app.app.test_client(), "/email-alerts/ingest"
    assert c.post(url, json=msg()).status_code == 401
    assert c.post(url, json=msg(), headers={"Authorization": "Bearer "}).status_code == 401
    old = ea.new_key()
    key = ea.new_key()
    assert c.post(url, json=msg(), headers={"Authorization": "Bearer " + old}).status_code == 401
    h = {"Authorization": "Bearer " + key}
    monkeypatch.setattr(ea, "ingest", lambda j: {"status": "ok", "listings": 2})
    assert c.post(url, json=msg(), headers=h).get_json()["listings"] == 2
    assert c.post(url, json=[1], headers=h).status_code == 400
    assert c.post(url, data=b"x" * (ea.MAX_BYTES + 1), headers=h).status_code == 413


def test_setup_page_is_admin_only_and_shows_the_key_once(monkeypatch):
    import app
    monkeypatch.setattr(app, "ADMIN_PW", "pw")
    c = app.app.test_client()
    assert c.get("/email-alerts").status_code == 302
    with c.session_transaction() as s:
        s["admin"] = True
    r = c.post("/email-alerts", data={"new_key": "1"})
    page = r.get_data(as_text=True)
    assert "/email-alerts/ingest" in page and "everyMinutes(15)" in page and r.headers["Cache-Control"] == "no-store"
    again = c.get("/email-alerts").get_data(as_text=True)
    assert "everyMinutes" not in again and "Replace my script" in again
    from dealsniper import db
    assert db.get_setting("email_key_hash") not in page


def test_upload_eml(monkeypatch):
    import io, app
    monkeypatch.setattr(app, "ADMIN_PW", "pw")
    c = app.app.test_client()
    with c.session_transaction() as s:
        s["admin"] = True
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"], m["Date"] = "eBay <ebay@ebay.com>", "New matches", "<1@x>", "Mon, 28 Dec 2026 10:00:00 +0000"
    m.set_content("plain")
    m.add_alternative(EBAY, subtype="html")
    parsed = ea.parse_eml(m.as_bytes())
    assert parsed["from"] == "eBay <ebay@ebay.com>" and "Geobasket" in parsed["html"] and parsed["date"]
    r = c.post("/email-alerts", data={"eml": (io.BytesIO(m.as_bytes()), "a.eml")}, content_type="multipart/form-data", follow_redirects=True)
    assert "Read 2 listing(s) from that eBay email." in r.get_data(as_text=True)
    assert "No watch covers it" in r.get_data(as_text=True)
    r = c.post("/email-alerts", data={"eml": (io.BytesIO(b"\xff\x00junk"), "a.eml")}, content_type="multipart/form-data", follow_redirects=True)
    assert r.status_code == 200


def test_script_is_valid_javascript(tmp_path):
    import shutil, subprocess
    src = ea.build_script("https://x.example/email-alerts/ingest", 'k"\\')
    assert "__" not in src
    if shutil.which("node"):
        f = tmp_path / "s.js"
        f.write_text(src)
        subprocess.run(["node", "--check", str(f)], check=True, timeout=20)
