"""Gender + size filters (feed, watch pages, feed.json, /search, /api/search) and image-search sorting.
No network: marketplaces, CLIP and live sources are faked."""
import json, os, re, sys, time
from html import unescape
from urllib.parse import parse_qs, urlparse
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import numpy as np
import pytest

from dealsniper import facets, search, sorting, sources
from dealsniper.facets import infer_gender, size_match, size_tokens

FX = os.path.join(os.path.dirname(__file__), "fixtures")


def fx(n):
    return open(os.path.join(FX, n), encoding="utf-8").read()


# ---------------------------------------------------------------- gender inference
@pytest.mark.parametrize("title,platform,want", [
    ("Rick Owens Men's Geobasket", "Poshmark", "mens"),
    ("Rick Owens MENS leather jacket", "2nd Street USA", "mens"),
    ("Margiela Women's Tabi boots", "Poshmark", "womens"),
    ("Prada womens loafers", "Poshmark", "womens"),
    ("Maison Margiela WMNS Replica sneaker", "Grailed", "womens"),
    ("Chanel ladies flats", "VSP", "womens"),
    ("Gucci female belt", "VSP", "womens"),
    ("Yohji Yamamoto unisex coat", "Grailed", "unisex"),
    ("Acne Studios Men's/Women's scarf", "Poshmark", "unisex"),
    ("Comme des Garcons Homme Plus jacket", "Yahoo JP", "mens"),
    ("リックオウエンス メンズ ジャケット", "Yahoo JP", "mens"),
    ("リックオウエンス レディース ワンピース", "Yahoo JP", "womens"),
    ("ナイキ ウィメンズ スニーカー", "Rakuma", "womens"),      # ウィメンズ contains メンズ: must not read as men's
    ("ヨウジヤマモト 男女兼用 コート", "Rakuma", "unisex"),
    ("ヨウジヤマモト ユニセックス コート", "Yahoo JP", "unisex"),
    ("마르지엘라 남성 자켓", "Bunjang", "mens"),
    ("마르지엘라 여성 자켓", "Bunjang", "womens"),
    ("마르지엘라 남녀공용 자켓", "Bunjang", "unisex"),
    ("Rick Owens Leather Dress Shirt", "VSP", "unknown"),      # 'dress shirt' is not a dress
    ("Rick Owens Lilies Mesh Tank Dress", "VSP", "womens"),
    ("Rick Owens Pumps", "VSP", "womens"),
    ("Rick Owens Geobasket", "VSP", "unknown"),
    ("Stone Island jacket", "Yahoo JP", "unknown"),
    ("Stone Island jacket", "Grailed", "mens"),                # Grailed is menswear-first
])
def test_infer_gender_titles(title, platform, want):
    assert infer_gender({"title": title, "platform": platform}) == want


def test_infer_gender_structured_signals_and_priority():
    assert infer_gender({"title": "Rick Owens Cardigan", "platform": "Grailed", "gender": "womenswear"}) == "womens"
    assert infer_gender({"title": "Rick Owens Cardigan", "platform": "Grailed", "gender": "menswear"}) == "mens"
    assert infer_gender({"title": "Rick Owens Cardigan", "platform": "Poshmark", "gender": "Women"}) == "womens"
    assert infer_gender({"title": "Rick Owens Cardigan", "platform": "Poshmark", "gender": "Men"}) == "mens"
    assert infer_gender({"title": "Rick Owens Cardigan", "platform": "2nd Street USA",
                         "gender": "Clothing - Women's Sweaters & Hoodies - Cardigan"}) == "womens"
    assert infer_gender({"title": "x", "platform": "Poshmark", "gender": "Unisex"}) == "unisex"
    # explicit title wording beats the department
    assert infer_gender({"title": "Women's tee", "platform": "Grailed", "gender": "menswear"}) == "womens"
    # URL path signal
    assert infer_gender({"title": "tee", "platform": "VSP", "url": "https://x.com/collections/womens-tops/p"}) == "womens"
    assert infer_gender({"title": "tee", "platform": "VSP", "url": "https://x.com/mens/p"}) == "mens"
    # Kids / empty / junk department fall through to the next signal
    assert infer_gender({"title": "tee", "platform": "Poshmark", "gender": "Kids"}) == "unknown"
    assert infer_gender({}) == "unknown"


def test_gender_ok_semantics():
    assert facets.gender_ok("mens", "mens") and facets.gender_ok("unisex", "mens") and facets.gender_ok("unknown", "mens")
    assert not facets.gender_ok("womens", "mens")
    assert facets.gender_ok("womens", "womens") and not facets.gender_ok("mens", "womens")
    assert facets.gender_ok("unisex", "womens") and facets.gender_ok("unknown", "womens")
    assert not facets.gender_ok("unknown", "mens", strict=True) and facets.gender_ok("unisex", "mens", strict=True)
    assert facets.gender_ok("unisex", "unisex") and not facets.gender_ok("mens", "unisex")
    assert all(facets.gender_ok(g, "") for g in ("mens", "womens", "unisex", "unknown"))


def test_real_fixtures_carry_gender():
    g = sources.parse_grailed(fx("grailed_margiela.html"))
    assert g and {l["gender"] for l in g} == {"menswear"} and all(infer_gender(l) == "mens" for l in g)
    p = sources.parse_poshmark(fx("poshmark_margiela.html"))
    assert any(l["gender"] == "Men" for l in p) and infer_gender(next(l for l in p if l["gender"] == "Men")) == "mens"
    s = sources.parse_2ndstreet(fx("secondstreet_rick.html"))
    assert [infer_gender(l) for l in s][:6].count("womens") >= 1 and "mens" in [infer_gender(l) for l in s]
    women = [l for l in s if "Women's" in l["extra"]]
    assert women and all(infer_gender(l) == "womens" for l in women)


# ---------------------------------------------------------------- size extraction + matching
@pytest.mark.parametrize("text,field,want", [
    ("EU 43 / US 10", True, {("eu", "43"), ("us", "10")}),
    ("27.5cm", True, {("cm", "27.5")}),
    ("M", True, {("", "M")}),
    ("2XL", True, {("", "XXL")}), ("XXL", True, {("", "XXL")}), ("xs", True, {("", "XS")}),
    ("Large", True, {("", "L")}), ("S/M", True, {("", "S"), ("", "M")}),
    ("One Size", True, {("", "OS")}), ("OS", True, {("", "OS")}), ("フリーサイズ", True, {("", "OS")}),
    ("US 9.5", True, {("us", "9.5")}), ("42 EU", True, {("eu", "42")}),
    ("IT 48", True, {("it", "48")}), ("JP 2", True, {("jp", "2")}),
    ("W32", True, {("w", "32"), ("", "32")}), ("32x30", True, {("w", "32"), ("", "32")}),
    ("34", True, {("", "34")}),
    # titles: only marked sizes / plausible bare sizes
    ("Rick Owens Geobasket size 42", False, {("", "42")}),
    ("Margiela Tabi boots 42", False, {("", "42")}),
    ("Rick Owens Jacket M", False, {("", "M")}),
    ("Rick Owens Hoodie XL black", False, {("", "XL")}),
])
def test_size_tokens(text, field, want):
    assert size_tokens(text, field) == want


@pytest.mark.parametrize("title", [
    "Rick Owens Geobasket $42", "Sneakers ¥4200 40% off", "Margiela 2042 tee", "Price $420 obo", "SS 22 jacket",
    "FW22 Rick Owens", "AW04 archive", "9/10 condition", "Prada 2000s vintage", "Jacket 32mm hardware",
    "Item No. 44 of 100", "Geobasket 1/1 grail",
])
def test_no_false_sizes_from_prices_years_or_codes(title):
    assert size_tokens(title) == set(), title


def test_size_match_multi_system_and_unknown():
    assert size_match({"size": "43", "title": ""}, "42, 43") is True
    assert size_match({"size": "", "title": "Geobasket size 40"}, "42, 43") is False
    assert size_match({"size": "", "title": "Geobasket"}, "42") is None
    assert size_match({"size": "M", "title": ""}, "") is True
    assert size_match({"size": "EU 42", "title": ""}, "42") is True
    assert size_match({"size": "EU 42", "title": ""}, "EU 42") is True
    assert size_match({"size": "US 9", "title": ""}, "US 9") is True
    assert size_match({"size": "US 9", "title": ""}, "EU 42") is False           # no guessed conversions
    assert size_match({"size": "EU 42", "title": ""}, "US 42") is False
    assert size_match({"size": "L", "title": ""}, "M, L") is True and size_match({"size": "L", "title": ""}, "m,xl") is False
    assert size_match({"size": "XXL", "title": ""}, "2XL") is True
    assert size_match({"size": "One size", "title": ""}, "os") is True
    assert size_match({"size": "32", "title": ""}, "W32") is True
    assert size_match({"size": "", "title": "Rick Owens tee $42"}, "42") is None   # price is not a size
    assert size_match({"size": "", "title": "Rick Owens tee, 2042 edition"}, "42") is None
    assert size_match({"size": "9.5", "title": ""}, "9") is False
    assert size_match({"size": "10", "title": "Geobasket 40"}, "40") is False       # the size field wins over the title
    assert size_match({"size": "10", "title": "Geobasket 40"}, "43") is True        # ...and US 10 converts to about EU 43


def test_watch_sizes_use_same_matcher():
    from dealsniper import filters
    assert filters.size_match({"size": "US 9", "title": ""}, "US 9, 10") is True
    assert filters.norm_sizes("EU 43 / US 10") == {"43", "10"}


def test_parse_args_and_row_ok():
    f = facets.parse_args({"gender": "Women", "size": " M ,  L", "strict": "1", "unk": "on"})
    assert f == {"gender": "womens", "size": "M , L", "strict": True, "unk": True, "q": "", "min_price": None, "max_price": None, "auction": False, "platform": ""}
    assert facets.parse_args({"gender": "bogus"})["gender"] == "" and not facets.active(facets.parse_args({}))
    row = {"title": "Rick Owens Men's tee", "platform": "Poshmark", "size": "M"}
    assert facets.row_ok(row, facets.parse_args({"gender": "mens", "size": "M"}))
    assert not facets.row_ok(row, facets.parse_args({"gender": "womens"}))
    assert not facets.row_ok(row, facets.parse_args({"size": "L"}))
    nosize = {"title": "Rick Owens tee", "platform": "Yahoo JP", "size": ""}
    assert not facets.row_ok(nosize, facets.parse_args({"size": "L"}))
    assert facets.row_ok(nosize, facets.parse_args({"size": "L", "unk": "1"}))
    assert facets.carry({"gender": "mens", "size": "M", "strict": True, "unk": False}) == [("gender", "mens"), ("size", "M"), ("strict", "1")]


# ---------------------------------------------------------------- sort helpers
def S(i, sim, price, auth, platform):
    return {"id": i, "sim": sim, "price": price, "auth_score": auth, "platform": platform, "title": f"t{i}", "url": f"u{i}"}


SROWS = [S(1, .9, 300, 80, "Poshmark"), S(2, .8, None, None, "grailed"), S(3, .7, 120, 95, "Yahoo JP"),
         S(4, .6, 450, None, "2nd Street USA"), S(5, .5, 200, 70, "Bunjang")]


@pytest.mark.parametrize("key", ["sim", "price", "auth_score", "platform"])
@pytest.mark.parametrize("d", ["asc", "desc"])
def test_sort_search_all_keys(key, d):
    out = sorting.sort_search(SROWS, key, d)
    vals = [sorting.search_value(r, key) for r in out]
    present = [v for v in vals if v is not None]
    assert present == sorted(present, reverse=(d == "desc"))
    assert all(v is None for v in vals[len(present):])      # missing values always last
    assert len(out) == len(SROWS)


def test_parse_search_defaults_and_aliases():
    assert sorting.parse_search({}) == ("sim", "desc")
    assert sorting.parse_search({"sort": "price"}) == ("price", "asc")
    assert sorting.parse_search({"sort": "price", "dir": "desc"}) == ("price", "desc")
    assert sorting.parse_search({"sort": "authenticity"}) == ("auth_score", "desc")
    assert sorting.parse_search({"sort": "marketplace"}) == ("platform", "asc")
    assert sorting.parse_search({"sort": "bogus", "dir": "asc"}) == ("sim", "desc")
    assert sorting.parse({"sort": "sim"}) == (None, None)    # the deal-table columns are unchanged
    assert sorting.header("sim", None, None, "/s", __import__("werkzeug.datastructures", fromlist=["x"]).MultiDict(), columns=sorting.SEARCH_COLUMNS)["label"] == "Match"


# ---------------------------------------------------------------- app-level
def listing_rec(wid, i, title, price, platform="Grailed", size="", gender=None, verdict="Verified Lead", auth=80, score=50, ok=1):
    return {"watch_id": wid, "id": f"fx{i}", "platform": platform, "title": title, "price": price, "score": score,
            "auth_score": auth, "verdict": verdict, "ok": ok, "size": size, "gender": gender, "url": f"https://e.com/{i}",
            "math": json.dumps({"market": price * 2, "discount": .5, "net_profit": 40, "roi": 0.4, "sell_on": "grailed", "comps": 5}), "reasons": "[]"}


DATA = [
    (1, "Rick Owens Men's Geobasket", 300, "Poshmark", "EU 42"),
    (2, "Rick Owens Women's Ramones", 280, "Poshmark", "US 8"),
    (3, "Rick Owens Geobasket", 310, "Grailed", "43"),                  # Grailed default -> mens
    (4, "Rick Owens unisex hoodie", 150, "Poshmark", "L"),
    (5, "Rick Owens cardigan", 90, "VSP", ""),                          # unknown gender, no size
    (6, "Rick Owens Dress", 400, "VSP", "S"),                           # womens (weak signal)
    (7, "リック・オウエンス メンズ スウェット M", 120, "Yahoo JP", ""),    # title-only size M + mens
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "f.db"))
    import importlib, app as appmod
    importlib.reload(appmod)
    now = time.time()
    with db.conn() as c:
        c.execute("UPDATE watches SET last_scan=? WHERE id=1", (now,))
        for i, t, p, plat, sz in DATA:
            rec = {**listing_rec(1, i, t, p, plat, sz), "first_seen": now, "last_seen": now}
            c.execute(f"INSERT INTO listings ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))
        rec = {**listing_rec(1, 8, "Rick Owens fake tee", 50, "Poshmark", "M", verdict="Quarantined: Likely Fake", auth=10, ok=0),
               "first_seen": now, "last_seen": now}
        c.execute(f"INSERT INTO listings ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))
        rec = {**listing_rec(1, 9, "Rick Owens Women's fake bag", 60, "Poshmark", "", verdict="Quarantined: Likely Fake", auth=10, ok=0),
               "first_seen": now, "last_seen": now}
        c.execute(f"INSERT INTO listings ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client(), db


def titles_html(html):
    return {unescape(t) for t in re.findall(r"rel=\"noopener\">(.*?)</a>", html)}


def feed_titles(c, qs=""):
    return {d["title"] for d in c.get("/feed.json?" + qs).get_json()["deals"]}


def test_listings_schema_has_gender_column(client):
    _, db = client
    with db.conn() as c:
        assert "gender" in [r["name"] for r in c.execute("PRAGMA table_info(listings)").fetchall()]
    db.init()   # migration is idempotent


def test_feed_json_gender(client):
    c, _ = client
    allt = feed_titles(c)
    assert len(allt) == 7
    men = feed_titles(c, "gender=mens")
    assert "Rick Owens Women's Ramones" not in men and "Rick Owens Dress" not in men
    assert {"Rick Owens Men's Geobasket", "Rick Owens Geobasket", "Rick Owens unisex hoodie", "Rick Owens cardigan"} <= men
    women = feed_titles(c, "gender=womens")
    assert "Rick Owens Men's Geobasket" not in women and "Rick Owens Geobasket" not in women   # Grailed default = mens
    assert {"Rick Owens Women's Ramones", "Rick Owens Dress", "Rick Owens unisex hoodie"} <= women
    assert feed_titles(c, "gender=unisex") == {"Rick Owens unisex hoodie"}
    strict = feed_titles(c, "gender=mens&strict=1")
    assert "Rick Owens cardigan" not in strict and "Rick Owens unisex hoodie" in strict
    j = c.get("/feed.json?gender=mens&size=L").get_json()
    assert j["filters"] == {"gender": "mens", "size": "L", "q": None, "min_price": None, "max_price": None, "auction": False, "platform": None} and {d["title"] for d in j["deals"]} == {"Rick Owens unisex hoodie"}
    assert all(d["gender"] in ("mens", "unisex", "unknown") for d in c.get("/feed.json?gender=mens").get_json()["deals"])


def test_feed_json_size(client):
    c, _ = client
    assert feed_titles(c, "size=42") == {"Rick Owens Men's Geobasket"}
    assert feed_titles(c, "size=US 8") == {"Rick Owens Women's Ramones"}
    assert feed_titles(c, "size=43") == {"Rick Owens Geobasket"}
    assert feed_titles(c, "size=M") == {"リック・オウエンス メンズ スウェット M"}
    assert feed_titles(c, "size=L, S") == {"Rick Owens unisex hoodie", "Rick Owens Dress"}
    assert "Rick Owens cardigan" not in feed_titles(c, "size=M,L,S")              # no size info -> hidden...
    assert "Rick Owens cardigan" in feed_titles(c, "size=M,L,S&unk=1")            # ...unless asked for
    assert feed_titles(c, "size=42&gender=womens") == set()
    assert len(feed_titles(c, "size=")) == 7 and len(feed_titles(c, "gender=")) == 7


def test_index_filters_ui_and_links(client):
    c, _ = client
    html = c.get("/?gender=womens&size=S&sort=price&dir=asc&platform=VSP").get_data(as_text=True)
    assert 'name="gender"' in html and 'name="size"' in html and 'list="size-list"' in html
    assert '<option value="womens" selected>' in html and 'value="S"' in html
    assert titles_html(html) == {"Rick Owens Dress"}
    # sort header links keep gender + size + platform
    hrefs = re.findall(r'<a class="sort[^"]*" href="([^"]+)"', html)
    assert hrefs
    for h in hrefs:
        q = parse_qs(urlparse(h.replace("&amp;", "&")).query)
        assert q["gender"] == ["womens"] and q["size"] == ["S"] and q["platform"] == ["VSP"]
    # hidden inputs keep sort/dir/platform when the form is re-applied, but never duplicate gender/size
    form = html.split('<form method="get" class="facets"')[1].split("</form>")[0]
    assert 'name="sort" value="price"' in form and '<option value="VSP" selected>' in form and form.count('name="platform"') == 1
    assert form.count('type="hidden" name="gender"') == 0 and form.count('type="hidden" name="size"') == 0
    assert "Clear all</a>" in html and "Remove this filter" in html      # chips + one-click clear (replaces the old "clear" link)
    all_html = c.get("/").get_data(as_text=True)
    assert len(titles_html(all_html)) == 7
    assert "No listings match" in c.get("/?gender=womens&size=XXL").get_data(as_text=True)


def test_watch_page_filters_both_tabs(client):
    c, _ = client
    html = c.get("/watch/1?gender=mens&size=42").get_data(as_text=True)
    assert titles_html(html) == {"Rick Owens Men's Geobasket"} and "Leads (1)" in html
    flagged = unescape(c.get("/watch/1?tab=flagged&gender=mens").get_data(as_text=True))
    assert "Rick Owens fake tee" in flagged and "Women's fake bag" not in flagged and "Leads (5)" in flagged
    flagged_w = unescape(c.get("/watch/1?tab=flagged&gender=womens").get_data(as_text=True))
    assert "Women's fake bag" in flagged_w and "fake tee" in flagged_w     # unknown gender stays unless strict
    assert "fake tee" not in c.get("/watch/1?tab=flagged&gender=womens&strict=1").get_data(as_text=True)
    assert "fake tee" in c.get("/watch/1?tab=flagged&size=M").get_data(as_text=True)
    # tab links + sort links keep every other param
    html = c.get("/watch/1?gender=womens&size=S&sort=price&dir=desc&platform=VSP").get_data(as_text=True)
    tabs = re.findall(r'<div class="tabs">(.*?)</div>', html, re.S)[0]
    for h in re.findall(r'href="([^"]+)"', tabs):
        q = parse_qs(urlparse(h.replace("&amp;", "&")).query)
        assert q["gender"] == ["womens"] and q["size"] == ["S"] and q["sort"] == ["price"] and q["dir"] == ["desc"] and q["platform"] == ["VSP"]
    assert "tab=deals" in tabs and "tab=flagged" in tabs
    for h in re.findall(r'<a class="sort[^"]*" href="([^"]+)"', html):
        q = parse_qs(urlparse(h.replace("&amp;", "&")).query)
        assert q["gender"] == ["womens"] and q["size"] == ["S"] and q["platform"] == ["VSP"]
    # filters + sort together
    html = c.get("/watch/1?gender=mens&sort=price&dir=asc").get_data(as_text=True)
    prices = [int(p.replace(",", "")) for p in re.findall(r'<td>\$([\d,]+)(?:</td>| <span class="landed)', html)]   # imports carry "+ $X landed"
    assert prices == sorted(prices) and len(prices) == 5


# ---- image search
def make_cand(i, title, price, platform, size="", gender="", auth=None, sim_vec=None, live=True):
    return {"platform": platform, "id": f"{platform}-{i}", "title": title, "price": price, "url": f"https://x/{platform}/{i}",
            "image": f"https://img/{i}.jpg", "condition": "Used", "extra": "", "size": size, "gender": gender,
            "emb": sim_vec, "phash": "0" * 16, "dhash": "0" * 16, "color": None, "verdict": "Live · not yet assessed",
            "auth_score": auth, "reasons": [], "live": live, "fake_words": False, "cat": None}


@pytest.fixture
def search_app(client, monkeypatch):
    c, db = client
    import app as A
    monkeypatch.setattr(A, "is_admin", lambda: True)
    rng = np.random.default_rng(1)
    base = rng.normal(size=512).astype(np.float32)
    base /= np.linalg.norm(base)

    def near(k):
        v = base + k * rng.normal(size=512).astype(np.float32) * 0.05
        return (v / np.linalg.norm(v)).astype(np.float32)
    qf = {"phash": "0" * 16, "dhash": "0" * 16, "color": None, "emb": base, "thumb": b"\xff\xd8x"}
    monkeypatch.setattr(search, "resolve_query", lambda upload=None, url=None: (qf, None, url or "u"))
    seen_plans = []
    LIVE = [
        make_cand(1, "Stone Island Men's jacket", 400, "Grailed", "L", "menswear", sim_vec=near(1)),
        make_cand(2, "Stone Island Women's jacket", 300, "Poshmark", "M", "Women", sim_vec=near(2)),
        make_cand(3, "ストーンアイランド メンズ ジャケット", 150, "Yahoo JP", "", "", sim_vec=near(3)),
        make_cand(4, "Stone Island unisex jacket", 500, "2nd Street USA", "XL", "", sim_vec=near(4)),
        make_cand(5, "Stone Island jacket", 250, "VSP", "", "", sim_vec=near(5)),
        make_cand(6, "스톤아일랜드 여성 자켓", 100, "Bunjang", "", "", sim_vec=near(6)),
    ]

    def fake_live(qf_, plan, **k):
        seen_plans.append(plan.get("facets"))
        lane = [l for l in LIVE if not plan.get("facets") or facets.row_ok(l, plan["facets"])]
        return lane, {"status": {"grailed": f"ok ({len(lane)})"}, "fetched": len(lane), "considered": len(lane),
                      "embedded": len(lane), "skipped": 0, "t_pages": 0.1, "t_total": 0.2, "rss_mb": 200}
    monkeypatch.setattr(search, "live_candidates", fake_live)
    c.post_search = lambda **d: c.post("/search", data={"image_url": "https://img/q.jpg", "hint": "Stone Island jacket", "mode": "live", **d})
    c.seen = seen_plans
    return c


def result_rows(html):
    return re.findall(r'<tr class="res" data-sim="([\d.]+)" data-price="([\d.]*)" data-auth="([\d.]*)" data-platform="([^"]*)" '
                      r'data-endsat="\d*" data-auc="[01]" data-gender="([^"]*)" data-size="([^"]*)" data-i="(\d+)"[^>]*>', html)


def test_search_page_has_controls_and_data_attributes(search_app):
    c = search_app
    get = c.get("/search").get_data(as_text=True)
    assert 'name="gender"' in get and 'name="size"' in get and 'name="sort"' in get and 'name="dir"' in get
    r = c.post_search()
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    rows = result_rows(html)
    assert len(rows) == 6
    for sim, price, auth, plat, g, size, i in rows:
        assert float(sim) > 0 and plat and g in ("mens", "womens", "unisex", "unknown")
    assert {r_[4] for r_ in rows} == {"mens", "womens", "unisex", "unknown"}
    # every sort control is present; none of them is a link that would re-run the search
    for k in ("sim", "price", "auth_score", "platform"):
        assert f'data-sort="{k}"' in html
    assert 'id="c-gender"' in html and 'id="c-size"' in html and 'id="rcount"' in html and "Showing 6 of 6 results" in html
    assert "no new search" in html and "function sortRows" in html and "function filt" in html
    assert 'href="/search?sort' not in html
    # gender + size tokens are exposed for the JS filter
    by_i = {int(r_[6]): r_ for r_ in rows}
    assert any("l" == r_[5] or r_[5] == "l" for r_ in rows)
    assert any(r_[3] == "grailed" for r_ in rows)


def test_search_server_side_sort_all_keys(search_app):
    c = search_app
    for key, d, idx, cast in [("price", "asc", 2, float), ("price", "desc", 2, float), ("platform", "asc", 3, str),
                              ("platform", "desc", 3, str), ("sim", "asc", 0, float), ("sim", "desc", 0, float)]:
        rows = result_rows(c.post_search(sort=key, dir=d).get_data(as_text=True))
        vals = [cast(r_[idx]) for r_ in rows if r_[idx] != ""]
        assert vals == sorted(vals, reverse=(d == "desc")), (key, d, vals)
    # authenticity: live results have none -> all 'missing', order falls back to best match
    rows = result_rows(c.post_search(sort="auth_score", dir="desc").get_data(as_text=True))
    sims = [float(r_[0]) for r_ in rows]
    assert sims == sorted(sims, reverse=True)
    # sort + dir are remembered in the form so the next search keeps them
    html = c.post_search(sort="price", dir="asc").get_data(as_text=True)
    assert 'id="vs-sort" value="price"' in html and 'id="vs-dir" value="asc"' in html


def test_search_server_side_gender_and_size(search_app):
    c = search_app
    def titles(**d):
        html = c.post_search(**d).get_data(as_text=True)
        return {unescape(t) for t in re.findall(r'rel="noopener">(.*?)</a>', html)}
    allt = titles()
    assert len(allt) == 6
    men = titles(gender="mens")
    assert not any(("Women" in t or "여성" in t) for t in men) and "ストーンアイランド メンズ ジャケット" in men and "Stone Island jacket" in men
    women = titles(gender="womens")
    assert "Stone Island Men's jacket" not in women and "Stone Island Women's jacket" in women and "스톤아일랜드 여성 자켓" in women
    assert titles(gender="womens", strict="1") == {"Stone Island Women's jacket", "스톤아일랜드 여성 자켓", "Stone Island unisex jacket"}
    assert titles(size="XL") == {"Stone Island unisex jacket"}
    assert titles(size="L, M") == {"Stone Island Men's jacket", "Stone Island Women's jacket"}
    assert titles(size="L, M", gender="mens") == {"Stone Island Men's jacket"}
    assert "Stone Island jacket" in titles(size="XL", unk="1")
    # the live sources receive the filters (so their quota goes to matching listings)
    c.seen.clear()
    c.post_search(gender="mens", size="L")
    assert c.seen[-1]["gender"] == "mens" and c.seen[-1]["size"] == "L"
    c.seen.clear()
    c.post_search()
    assert c.seen[-1] is None
    html = c.post_search(gender="womens", size="M").get_data(as_text=True)
    assert '<option value="womens" selected>' in html and 'name="size" value="M"' in html
    assert "Showing 1 of 1 results" in html


def test_search_filters_apply_to_indexed_listings(search_app):
    c = search_app
    from dealsniper import db, tagger
    with db.conn() as cx:   # give three indexed listings an embedding so the indexed layer can rank them
        for i in (1, 2, 3):
            cx.execute("INSERT INTO images(url, phash, dhash, color, emb, fetched_at) VALUES(?,?,?,?,?,?)",
                       (f"https://e.com/img{i}", "0" * 16, "0" * 16, "null",
                        __import__("dealsniper.vision", fromlist=["x"]).to_bytes(np.ones(512, dtype=np.float32) / np.sqrt(512)), time.time()))
            cx.execute("UPDATE listings SET image=? WHERE id=?", (f"https://e.com/img{i}", f"fx{i}"))
    rows = lambda **d: {unescape(t) for t in re.findall(r'rel="noopener">(.*?)</a>', c.post("/search", data={"image_url": "https://img/q.jpg", "mode": "indexed", **d}).get_data(as_text=True))}
    assert len(rows()) == 3
    assert rows(gender="womens") == {"Rick Owens Women's Ramones"}
    assert rows(gender="mens") == {"Rick Owens Men's Geobasket", "Rick Owens Geobasket"}
    assert rows(size="42") == {"Rick Owens Men's Geobasket"}


def test_api_search_sort_filters_indexed(search_app):
    c = search_app
    from dealsniper import db, vision
    with db.conn() as cx:
        for i, (t, p, plat, sz) in enumerate([d[1:] for d in DATA[:4]], start=1):
            cx.execute("INSERT INTO images(url, phash, dhash, color, emb, fetched_at) VALUES(?,?,?,?,?,?)",
                       (f"https://e.com/img{i}", "0" * 16, "0" * 16, "null",
                        vision.to_bytes(np.ones(512, dtype=np.float32) / np.sqrt(512)), time.time()))
            cx.execute("UPDATE listings SET image=? WHERE id=?", (f"https://e.com/img{i}", f"fx{i}"))
    post = lambda **d: c.post("/api/search", data={"image_url": "https://img/q.jpg", **d})
    j = post().get_json()
    assert j["sort"] == "sim" and j["dir"] == "desc" and j["count"] == 4 and set(j["filters"]) == {"gender", "size", "q", "min_price", "max_price", "auction", "platform"}
    j = post(sort="price", dir="asc", gender="mens").get_json()
    prices = [r["price"] for r in j["results"]]
    assert prices == sorted(prices) and j["sort"] == "price" and j["dir"] == "asc" and j["filters"]["gender"] == "mens"
    assert [r["price"] for r in j["results"]] == [150, 300, 310] and all(r["gender"] in ("mens", "unisex") for r in j["results"])
    j = post(sort="price", dir="desc", gender="mens").get_json()
    assert [r["price"] for r in j["results"]] == [310, 300, 150]
    j = post(sort="platform", dir="asc").get_json()
    plats = [r["platform"].lower() for r in j["results"]]
    assert plats == sorted(plats)
    j = post(sort="auth_score", dir="desc").get_json()
    assert [r["auth_score"] for r in j["results"]] == [80, 80, 80, 80]
    j = post(size="EU 42").get_json()
    assert [r["title"] for r in j["results"]] == ["Rick Owens Men's Geobasket"] and j["results"][0]["size"] == "EU 42"
    assert post(gender="womens", size="42").get_json()["results"] == []
    # JSON body works too
    jj = c.post("/api/search", json={"image_url": "https://img/q.jpg", "gender": "womens", "sort": "price", "dir": "asc"}).get_json()
    assert [r["price"] for r in jj["results"]] == [150, 280, 400][:len(jj["results"])] or all(
        r["gender"] in ("womens", "unisex", "unknown") for r in jj["results"])
    assert all(r["gender"] != "mens" for r in jj["results"])


def test_api_search_live_gets_filters(search_app):
    c = search_app
    j = c.post("/api/search?live=1", data={"image_url": "https://img/q.jpg", "hint": "Stone Island jacket", "gender": "womens",
                                           "sort": "price", "dir": "asc"}).get_json()
    assert c.seen[-1]["gender"] == "womens"
    titles = [r["title"] for r in j["results"] if r.get("live")]
    assert titles and not any("Men's" in t or "メンズ" in t for t in titles)
    prices = [r["price"] for r in j["results"]]
    assert prices == sorted(prices)


def test_existing_pages_still_ok(client):
    c, _ = client
    for p in ["/", "/feed.json", "/search", "/watch/1", "/watch/1?tab=flagged", "/?gender=bogus&size=%00"]:
        assert c.get(p).status_code == 200, p
