"""Cleanup pass: q / min_price / max_price filters + active-filter chips on every page, Saved listings, quick-zoom modal,
broken-image fallback, header polish, the POST /watches/new 500 fix and the seed backfill of Yahoo JP / Rakuma sources.
Parity rule: whatever the main feed (/) gets, /watch/<id> (both tabs), /search and the JSON endpoints get too."""
import json, os, re, sys
from html import unescape
from urllib.parse import parse_qs, urlparse
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

from dealsniper import facets
from test_filters_and_search_sort import client, search_app, titles_html  # noqa: F401  (fixtures + helper)


def get(c, url, view=None, img=None):
    if view:
        c.set_cookie("ds_view", view)
    if img:
        c.set_cookie("ds_img_size", img)
    r = c.get(url)
    assert r.status_code == 200, url
    return r.get_data(as_text=True)


def feed(c, qs):
    r = c.get("/feed.json?" + qs)
    assert r.status_code == 200, qs
    return {d["title"] for d in r.get_json()["deals"]}


# ---------------------------------------------------------------- parsing (never an error)
@pytest.mark.parametrize("raw,want", [("100", 100.0), ("$1,250.50", 1250.5), (" 5 ", 5.0), ("0", 0.0), ("", None), ("abc", None),
                                      ("-5", None), ("nan", None), ("inf", None), ("1e99", None), (None, None), ("1.2.3", None)])
def test_price_parsing(raw, want):
    assert facets.parse_args({"min_price": raw})["min_price"] == want


def test_parse_q_price_swap_and_active():
    f = facets.parse_args({"q": "  stone   island ", "min_price": "500", "max_price": "100"})
    assert f["q"] == "stone island" and (f["min_price"], f["max_price"]) == (100.0, 500.0)      # swapped
    assert len(facets.parse_args({"q": "x" * 500})["q"]) == facets.MAX_Q
    assert not facets.active(facets.parse_args({"min_price": "abc", "max_price": "-1", "q": "  "}))
    assert facets.active(facets.parse_args({"min_price": "0"})) and facets.active(facets.parse_args({"q": "a"}))
    assert facets.carry(facets.parse_args({"q": "a b", "min_price": "100", "max_price": "400.5"})) == \
        [("q", "a b"), ("min_price", "100"), ("max_price", "400.5")]
    assert facets.price_label(100, 400) == "$100–$400" and facets.price_label(100, None) == "≥ $100" and facets.price_label(None, 5) == "≤ $5"


def test_row_ok_q_matches_title_brand_seller_platform_and_all_terms():
    l = {"title": "Rick Owens Geobasket", "platform": "Poshmark", "seller": "sneakerhead77", "price": 300}
    ok = lambda **k: facets.row_ok(l, facets.parse_args(k))
    assert ok(q="geobasket") and ok(q="GEOBASKET rick") and ok(q="sneakerhead") and ok(q="posh") and not ok(q="geobasket dress")
    assert ok(min_price="300") and ok(max_price="300") and not ok(min_price="301") and not ok(max_price="299")
    assert not facets.row_ok({"title": "x", "price": None}, facets.parse_args({"min_price": "1"}))    # no price can't be in a range
    assert facets.row_ok({"title": "x", "price": None}, facets.parse_args({"q": "x"}))


# ---------------------------------------------------------------- main feed + feed.json
def test_feed_json_q_and_price(client):
    c, _ = client
    assert feed(c, "q=geobasket") == {"Rick Owens Men's Geobasket", "Rick Owens Geobasket"}
    assert feed(c, "q=geobasket&min_price=305") == {"Rick Owens Geobasket"}
    assert feed(c, "min_price=100&max_price=300") == {"Rick Owens Men's Geobasket", "Rick Owens Women's Ramones", "Rick Owens unisex hoodie",
                                                     "リック・オウエンス メンズ スウェット M"}
    assert feed(c, "max_price=100") == {"Rick Owens cardigan"}
    assert feed(c, "q=poshmark&gender=womens") == {"Rick Owens Women's Ramones", "Rick Owens unisex hoodie"}
    assert len(feed(c, "q=")) == 7 and len(feed(c, "min_price=abc&max_price=")) == 7        # invalid -> ignored, no 500
    j = c.get("/feed.json?q=rick&min_price=10&max_price=nope").get_json()
    assert j["filters"] == {"gender": None, "size": None, "q": "rick", "min_price": 10.0, "max_price": None, "auction": False, "platform": None}


def test_index_chips_count_clear_all_and_parameter_preservation(client):
    c, _ = client
    url = "/?q=geobasket&min_price=100&max_price=400&gender=mens&size=EU 42&unk=1&platform=Poshmark&sort=price&dir=asc"
    h = get(c, url)
    assert titles_html(h) == {"Rick Owens Men's Geobasket"}
    assert "Showing <b>1</b> result</span>" in h
    chips = re.findall(r'<a class="chip" href="([^"]+)"[^>]*>(.*?) <span', h)
    labels = [unescape(l) for _, l in chips]
    assert labels == ["Marketplace: Poshmark", "Men's", "Size: EU 42 (+ no size)", "$100–$400", "“geobasket”"]
    # every chip removes exactly its own filter and keeps all the others (+ sort)
    drops = [{"platform"}, {"gender", "strict"}, {"size", "unk"}, {"min_price", "max_price"}, {"q"}]
    full = parse_qs(urlparse(url).query)
    for (href, _), gone in zip(chips, drops):
        q = parse_qs(urlparse(unescape(href)).query)
        assert set(q) == (set(full) - gone), href
        assert q["sort"] == ["price"] and q["dir"] == ["asc"]
    clear = unescape(re.search(r'<a class="clearall" href="([^"]+)"', h).group(1))
    assert parse_qs(urlparse(clear).query) == {"sort": ["price"], "dir": ["asc"]}
    # sort links keep q + prices
    for href in re.findall(r'<a class="sort[^"]*" href="([^"]+)"', h):
        q = parse_qs(urlparse(unescape(href)).query)
        assert q["q"] == ["geobasket"] and q["min_price"] == ["100"] and q["max_price"] == ["400"]
    # the filter form keeps sort/dir/platform as hidden inputs but supplies q / min / max itself (no duplicates)
    form = h.split('<form method="get" class="facets"')[1].split("</form>")[0]
    assert 'name="sort" value="price"' in form and form.count('type="hidden" name="q"') == 0
    assert 'name="q" type="search" value="geobasket"' in form and 'name="min_price"' in form and 'value="400"' in form
    assert 'data-qsearch' in form


def test_index_no_filters_has_count_but_no_chips_and_empty_state(client):
    c, _ = client
    h = get(c, "/")
    assert "Showing <b>7</b> results" in h and 'class="chip"' not in h and "Clear all" not in h
    e = get(c, "/?q=zzzznothing&min_price=1")
    assert "Showing <b>0</b> results" in e and "No listings match these filters" in e and "Clear all" in e
    assert get(c, "/?min_price=abc&max_price=&q=").count('class="chip"') == 0      # invalid values: page still renders, no chip


# ---------------------------------------------------------------- watch pages (both tabs)
def test_watch_page_q_price_both_tabs_and_tab_links(client):
    c, _ = client
    h = get(c, "/watch/1?q=geobasket&min_price=305")
    assert titles_html(h) == {"Rick Owens Geobasket"} and "Showing <b>1</b> result</span>" in h
    assert '“geobasket”' in h and "$305" in h
    tabs = re.findall(r'<div class="tabs">(.*?)</div>', h)[0]
    for href in re.findall(r'href="([^"]+)"', tabs):
        q = parse_qs(urlparse(unescape(href)).query)
        assert q["q"] == ["geobasket"] and q["min_price"] == ["305"] and "tab" in q
    f = get(c, "/watch/1?tab=flagged&q=fake&max_price=55")
    assert titles_html(f) == {"Rick Owens fake tee"} and "Showing <b>1</b> result</span>" in f
    assert titles_html(get(c, "/watch/1?tab=flagged&q=fake&min_price=70")) == set()
    assert "No listings match these filters" in get(c, "/watch/1?tab=flagged&q=fake&min_price=70")
    assert get(c, "/watch/1?tab=nonsense&q=geobasket").count("Showing <b>") == 1       # unknown tab falls back to Leads
    assert get(c, "/watch/1?min_price=abc&max_price=-4").count('class="chip"') == 0


# ---------------------------------------------------------------- image search: server side + instant client side
def test_search_server_side_q_and_price(search_app):
    c = search_app
    h = c.post_search(min_price="200", max_price="450", q="stone").get_data(as_text=True)
    shown = titles_html(h)
    assert "Stone Island Men's jacket" in shown and "Stone Island Women's jacket" in shown and "Stone Island jacket" in shown
    assert "Stone Island unisex jacket" not in shown and "ストーンアイランド メンズ ジャケット" not in shown      # 500 > max, 150 < min
    h2 = c.post_search(q="メンズ").get_data(as_text=True)
    assert titles_html(h2) == {"ストーンアイランド メンズ ジャケット"}
    bad = c.post_search(min_price="abc", max_price="-3")
    assert bad.status_code == 200 and len(titles_html(bad.get_data(as_text=True))) == 6
    assert c.seen[-1] is None           # invalid prices are not an active filter


def test_search_page_client_side_filter_bar_and_data(search_app):
    c = search_app
    h = c.post_search(q="stone", min_price="100").get_data(as_text=True)
    for needle in ('id="c-q"', 'id="c-min"', 'id="c-max"', 'data-qsearch', 'id="rchips"', "function chips()", "function drawChips()",
                   "Clear all", "QM.matches(r._q", "window.QM=", "Showing '+n+' of '", "r._q||(r._q=qtext(r))"):
        assert needle in h, needle
    assert 'id="c-q" type="search" value="stone"' in h and 'id="c-min" type="number" min="0" step="any" inputmode="decimal" value="100"' in h
    assert 'name="min_price"' in h and 'name="max_price"' in h and 'name="q"' in h        # server form
    # every row and every card carries what the JS filters on: price + a lower-cased search haystack
    rows = re.findall(r'<tr class="res"[^>]*data-price="([\d.]*)"', h)
    qs = re.findall(r'<span class="(?:acts|lw)" data-l="[^"]*" data-q="([^"]*)"', h)
    assert len(rows) == 4 and len(qs) == 8 and all(q == q.lower() and "stone" in q for q in qs)      # q=stone filtered server-side too


# ---------------------------------------------------------------- /api/search
def test_api_search_q_price_and_bad_input(search_app):
    c = search_app
    post = lambda **d: c.post("/api/search", data={"image_url": "https://img/q.jpg", "hint": "Stone Island jacket", **d})
    j = post(live="1", q="jacket", min_price="200", max_price="450").get_json()
    assert j["filters"] == {"gender": None, "size": None, "q": "jacket", "min_price": 200.0, "max_price": 450.0, "auction": False, "platform": None}
    assert {r["title"] for r in j["results"]} == {"Stone Island Men's jacket", "Stone Island Women's jacket", "Stone Island jacket"}
    assert all(200 <= r["price"] <= 450 for r in j["results"])
    ok = post(live="1", min_price="x", max_price="y", q="")
    assert ok.status_code == 200 and ok.get_json()["count"] == 6
    # JSON body with odd types never 500s
    r = c.post("/api/search", json={"image_url": "https://img/q.jpg", "gender": 5, "size": 7, "q": ["a"], "min_price": {"x": 1}})
    assert r.status_code == 200
    r = c.post("/api/search", json=[1, 2])
    assert r.status_code in (200, 400)


# ---------------------------------------------------------------- Saved, zoom, fallback, header (all views)
def test_save_and_zoom_controls_on_every_listing_view(client, search_app):
    c = search_app
    with client[1].conn() as cx:
        cx.execute("UPDATE listings SET image='https://img.fril.jp/img/1/m/2.jpg?1' WHERE id IN (SELECT id FROM listings LIMIT 3)")
    pages = {"/": "feed", "/watch/1": "watch", "/watch/1?tab=flagged": "watch"}
    for url in pages:
        for view in ("gallery", "table"):
            h = get(c, url, view)
            assert 'class="sv"' in h and 'class="sv sv-s"' in h, url              # card + row save buttons
            assert 'class="acts" data-l="' in h and 'class="lw" data-l="' in h, url
            assert 'id="zm"' in h and 'Open listing ↗' in h, url
    h = get(c, "/")
    m = re.search(r'<span class="acts" data-l="([^"]*)"', h)
    data = json.loads(unescape(m.group(1)))
    assert set(data) - {"size_eq", "profit", "deal"} == {"url", "title", "price", "image", "platform", "size", "gender"} and data["url"].startswith("https://e.com/")
    assert data.get("deal", "/deal/").startswith("/deal/")   # scored listings link their deal page
    assert 'class="zm thb"' in h and 'class="zm"' in h            # photo-zoom on thumbnails and gallery cards
    s = c.post_search().get_data(as_text=True)
    assert s.count('class="sv"') == 6 and s.count('class="sv sv-s"') == 6


def test_base_shell_header_modal_fallback_backtotop_shortcuts(client):
    c, _ = client
    for url in ("/", "/watch/1", "/watch/1?tab=flagged", "/search", "/engine", "/sources", "/settings", "/saved"):
        h = get(c, url)
        assert 'class="brand"' in h and '<nav class="nav"' in h and 'href="/saved"' in h and 'class="cnt saved-count"' in h, url
        assert 'data-ds="view" data-v="gallery"' in h and 'data-ds="img" data-v="xl"' in h and 'href="/settings"' in h, url
        assert 'id="zm"' in h and 'role="dialog"' in h and 'id="totop"' in h, url
        assert "Photo unavailable" in h and "document.addEventListener('error'" in h, url        # broken-image fallback
        assert "e.key==='Escape'" in h and "e.key==='/'" in h and "[data-qsearch]" in h, url       # shortcuts
        assert "ds_saved" in h and "localStorage" in h, url
        assert 'href="/feed.json"' in h and h.count('<nav class="nav"') == 1
        assert h.index("localStorage") < h.index("<style>") and h.index("document.addEventListener('error'") < h.index("<style>")
    # current page is highlighted in the nav
    assert re.search(r'<a href="/engine" class="on" aria-current="page">', get(c, "/engine"))
    assert re.search(r'<a href="/" class="on" aria-current="page">', get(c, "/"))
    assert 'class="savedlink on"' in get(c, "/saved")


def test_saved_page_renders_shell(client):
    c, _ = client
    h = get(c, "/saved")
    for needle in ('id="sv-gal"', 'id="sv-rows"', 'id="sv-clear"', 'data-rm', "window.DS.load()", "Kept in this browser only",
                   'class="v-gal"', 'class="card v-table"', 'id="sv-q"'):
        assert needle in h, needle
    assert "ds:saved" in h and "Remove all saved listings" in h


def test_broken_image_and_no_photo_wording(client):
    c, db = client
    with db.conn() as cx:
        cx.execute("UPDATE listings SET image='' WHERE id IN (SELECT id FROM listings LIMIT 1)")
    h = get(c, "/")
    assert 'class="noimg">No photo<' in h and "no photo" not in h
    assert ".thx{" in h and ".gc .noimg{" in h


# ---------------------------------------------------------------- POST /watches/new regression
def test_new_watch_without_sources_rerenders_instead_of_500(client):
    c, db = client
    form = {"name": "Prada nylon", "niche": "outerwear", "query": "nylon", "min_discount": "30", "min_profit": "40",
            "ask_to_sale": "80", "import_duty": "12", "import_ship": "30", "interval_min": "45",
            "ship_out": "12", "retail": "$1,200", "max_price": "700", "sizes": "M"}
    n = len(db.get_watches())
    r = c.post("/watches/new", data=form)
    assert r.status_code == 200
    h = r.get_data(as_text=True)
    assert "Add at least one source" in h and len(db.get_watches()) == n
    # what was typed comes back as typed (percent fields as percents, not as fractions-of-strings)
    for name, val in (("min_discount", "30"), ("ask_to_sale", "80"), ("import_duty", "12"),
                      ("min_profit", "40.0"), ("interval_min", "45"), ("import_ship", "30.0"), ("name", "Prada nylon")):
        assert f'name="{name}" value="{val}"' in h, name
    assert 'name="retail" value="1200.0"' in h and 'name="max_price" value="700.0"' in h
    # blank / garbage numbers fall back to the defaults instead of crashing
    r = c.post("/watches/new", data={"name": "x", "min_discount": "abc", "import_duty": "", "interval_min": "zz"})
    assert r.status_code == 200 and 'name="min_discount" value="25"' in r.get_data(as_text=True)


def test_edit_watch_bad_sources_json_rerenders_instead_of_500(client, monkeypatch):
    c, _ = client
    import app as A
    monkeypatch.setattr(A, "is_admin", lambda: True)
    r = c.post("/watch/1/edit", data={"name": "Rick", "min_discount": "30", "sources": "{not json", "interval_min": "30"})
    assert r.status_code == 200 and "Sources must be valid JSON" in r.get_data(as_text=True)


# ---------------------------------------------------------------- seed backfill (why Bottega had no Yahoo JP / Rakuma)
def test_seed_backfills_jp_sources_once_and_never_overwrites(client):
    c, db = client
    from dealsniper import seeds
    by = {w["name"]: w for w in db.get_watches()}
    b, st = by["Bottega Veneta coats"], by["Stone Island Shadow Project / Ghost"]
    for w in (b, st):
        src = {k: v for k, v in w["sources"].items() if k not in ("yahoojp", "rakuma")}
        db.save_watch({"sources": src, "must_include": "coat|jacket" if w is b else "shadow"}, w["id"])
    custom = {**by["Rick Owens Geobasket"]["sources"], "yahoojp": {"query": "my own query"}}
    db.save_watch({"sources": {k: v for k, v in custom.items() if k != "rakuma"}}, by["Rick Owens Geobasket"]["id"])
    db.set_setting("seeds_v4_jp_sources", "0")
    seeds.seed(db)
    now = {w["name"]: w for w in db.get_watches()}
    assert now["Bottega Veneta coats"]["sources"]["yahoojp"] == {"query": "ボッテガヴェネタ コート"}
    assert now["Bottega Veneta coats"]["sources"]["rakuma"]["query"] == "ボッテガヴェネタ コート"
    assert "コート" in now["Bottega Veneta coats"]["must_include"] and "coat" in now["Bottega Veneta coats"]["must_include"]
    assert "シャドウ" in now["Stone Island Shadow Project / Ghost"]["must_include"]
    assert now["Rick Owens Geobasket"]["sources"]["yahoojp"] == {"query": "my own query"}          # never overwritten
    assert "rakuma" in now["Rick Owens Geobasket"]["sources"]
    before = db.get_watch(b["id"])["sources"]
    seeds.seed(db)                                                                                    # idempotent
    assert db.get_watch(b["id"])["sources"] == before and db.get_setting("seeds_v4_jp_sources") == "1"
