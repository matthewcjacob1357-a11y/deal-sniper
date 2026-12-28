"""Item search: the matcher (Python and its JS twin), typo fixing, cheapest-first order, searching past the top 400,
and typed marketplace search without a photo."""
import json, os, re, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

from dealsniper import authenticity, facets, filters, query, search, sorting
from test_filters_and_search_sort import client, titles_html  # noqa: F401  (fixture + helper)

CASES = [  # (text, query, matches?)
    ("Arc'teryx Alpha SV Jacket", "arcteryx jackets", True), ("Stüssy 8 Ball Hoodie", "stussy hoodies", True),
    ("Salomon XT-6 Advanced", "xt6", True), ("Salomon XT6", "xt-6", True), ("Rick Owens Geo Basket", "geobasket", True),
    ("North Face Nuptse", "tnf", True), ("The North Face Nuptse", "northface nuptse", True), ("CDG Play tee", "comme des garcons t-shirt", True),
    ("Owens, Rick ramones", "rick owens", True), ("Maison Margiela GAT", "german army trainers", True),
    ("Supreme gray crewneck", "grey crew neck", True), ("sneakerhead77", "sneakerhead", True), ("Poshmark", "posh", True),
    ("Rick Owens Geobasket", "basket", True), ("Yeezy350 V2", "350", True), ("Yeezy 3500", "350", False),
    ("Rick Owens womens hoodie", "mens hoodie", False), ("Rick Owens Men's hoodie", "men hoodie", True),
    ("Stone Island skirt", "shirt", False), ("Stone Island jacket", "jacket for men", False), ("Prada bag", "the prada bag", True),
    # exclusions, phrases, either-or
    ("Stone Island jacket kids", "stone island -kids", False), ("Stone Island jacket", "stone island -kids", True),
    ("ストーンアイランド キッズ", "stone island -kids", False), ("Patrick jacket", "jacket -rick", True),
    ("Off-White tee", "off-white", True), ("Island of Stone jacket", '"stone island"', False), ("Stone Island jacket", '"stone island" jacket', True),
    ("Grey t-shirt", '"tee"', False), ("Margiela crewneck", "margiela hoodie OR crewneck", True), ("Margiela boots", "margiela hoodie|crewneck", False),
    ("Prada loafers", "rick owens OR prada loafers", True), ("Gucci loafers", "rick owens OR prada loafers", False),
    # untranslated Japanese / Korean titles
    ("リック・オウエンス ジオバスケット 27cm", "rick owens geobasket", True), ("스톤아일랜드 자켓", "stone island jacket", True),
    ("コムデギャルソン シャツ", "cdg shirt", True), ("マルジェラ ジャーマントレーナー", "margiela gat", True),
    ("マルジェラ ジャーマントレーナー", "margiela sweatshirt", False), ("ナイロン マウンテンパーカー", "hoodie", False),
    ("ﾌﾟﾗﾀﾞ ジャケット 黒", "prada black jacket", True), ("プラダ スウェット", "スウェット", True), ("ウール コート", "wool coat", True),
    ("", "x", False), ("anything", "", True), ("anything", '-  "" OR |', True), ("a (b) [c]", "((( [c]", True),
]
FIXES = [  # (query, listings, corrected)
    ("margela gat", ["Maison Margiela GAT"], "margiela gat"), ("leahter jacket", [], "leather jacket"),
    ("geobaskte", ["Rick Owens Geobasket"], "geobasket"), ("skirt", ["blue shirt"], None), ("skir", ["blue shirt"], None),
    ("fendi", [], None), ("dries van noten", [], None), ("coach bag", [], None), ('"margela"', [], None), ("jacket -margela", [], None),
    ("kapitol", ["Kapitol tee"], None), ("wtaps", ["wtaps shirt"], None), ("hoodie|jackte", [], "hoodie|jacket"),
]


@pytest.mark.parametrize("text,q,want", CASES)
def test_matches(text, q, want):
    assert query.matches(text, q) is want


@pytest.mark.parametrize("q,texts,want", FIXES)
def test_correct(q, texts, want):
    assert query.correct(q, texts) == want


def test_browser_matcher_agrees_with_python():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(here, "templates", "_qmatch.html"), encoding="utf-8").read()
    js = re.search(r"<script>(.*)</script>", src, re.S).group(1).replace("{{ query_js|tojson }}", json.dumps(query.js_config()))
    # every text against every query, so disagreements outside the hand-written expectations show up too
    texts, qs = [c[0] for c in CASES], [c[1] for c in CASES]
    js = "var window={};" + js + ";var I=JSON.parse(require('fs').readFileSync(0,'utf8'));process.stdout.write(JSON.stringify(" \
        "[I.q.map(function(q){return I.t.map(function(t){return window.QM.matches(t,q)})}),I.f.map(function(f){return window.QM.correct(f[0],f[1])})]))"
    out = subprocess.run([node, "-e", js], input=json.dumps({"t": texts, "q": qs, "f": FIXES}), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    got, fixes = json.loads(out.stdout)
    bad = [(q, t, got[i][j]) for i, q in enumerate(qs) for j, t in enumerate(texts) if got[i][j] is not query.matches(t, q)]
    assert not bad
    assert fixes == [f[2] for f in FIXES]


# ---------------------------------------------------------------- order: good matches first, cheapest first
def test_cheapest_good_match_first_and_landed_cost_counts():
    rows = [{"id": "us", "tier": 2, "price": 200}, {"id": "jp", "tier": 2, "price": 180, "ship": {"total": 60}},
            {"id": "loose", "tier": 1, "price": 5}, {"id": "none", "tier": 2, "price": None}, {"id": "cheap", "tier": 2, "price": 90}]
    assert [r["id"] for r in sorting.cheapest_match(rows)] == ["cheap", "us", "jp", "none", "loose"]
    assert query.score("rick geobasket", "Rick Owens Geobasket")[2] == 2
    assert query.score("rick geobasket", "Patrick Geobasket")[2] == 1 and query.score("rick geobasket", "Rick tee")[2] == 0
    assert query.score("rick -tee", "Rick tee")[2] == -1


def prices(c, url):
    return [d["price"] for d in c.get(url).get_json()["deals"]]


def test_every_surface_sorts_cheapest_first_unless_a_sort_is_chosen(client):
    c, _ = client
    p = prices(c, "/feed.json?q=rick owens geobasket")
    assert len(p) == 2 and p == sorted(p)
    assert prices(c, "/feed.json?q=rick owens geobasket&sort=price&dir=desc") == sorted(p, reverse=True)
    for url in ("/?q=geobasket", "/watch/1?q=geobasket"):
        h = c.get(url).get_data(as_text=True)
        got = [int(x) for x in re.findall(r'<div class="pr">\$(\d+)', h)]
        assert got == sorted(got) and len(got) == 2, url
        assert "cheapest good matches first" in h
    h = c.get("/?q=geobasket&sort=net").get_data(as_text=True)
    assert "Sort by cheapest match" in h


def test_typo_is_fixed_and_said(client):
    c, _ = client
    j = c.get("/feed.json?q=geobaskte").get_json()
    assert len(j["deals"]) == 2 and j["q_corrected"] == "geobasket" and j["filters"]["q"] == "geobaskte"
    for url in ("/?q=geobaskte", "/watch/1?q=geobaskte"):
        h = c.get(url).get_data(as_text=True)
        assert "these are results for <b>geobasket</b>" in h and 'value="geobaskte"' in h
        assert "/search?hint=geobasket" in h
    assert c.get("/feed.json?q=geobasket").get_json()["q_corrected"] is None


def test_search_reaches_listings_outside_the_top_400(client):
    c, db = client
    with db.conn() as cx:
        row = dict(cx.execute("SELECT * FROM listings WHERE ok=1 ORDER BY score DESC LIMIT 1").fetchone())
        for i in range(450):
            r = {**row, "id": f"fill-{i}", "title": "Filler tee", "title_en": "", "score": 99, "url": f"https://e.com/f{i}"}
            cx.execute(f"INSERT INTO listings({','.join(r)}) VALUES({','.join('?' * len(r))})", list(r.values()))
        r = {**row, "id": "deep", "title": "Undercover fishtail parka", "title_en": "", "score": 1, "url": "https://e.com/deep"}
        cx.execute(f"INSERT INTO listings({','.join(r)}) VALUES({','.join('?' * len(r))})", list(r.values()))
    assert [d["title"] for d in c.get("/feed.json?q=undercover parka").get_json()["deals"]] == ["Undercover fishtail parka"]
    assert "Undercover fishtail parka" in titles_html(c.get("/?q=fishtail").get_data(as_text=True))
    assert c.get("/feed.json?q=zzzznothing").get_json()["deals"] == []


# ---------------------------------------------------------------- typed marketplace search
def test_plan_keeps_model_words():
    p = search.plan_live({}, "geobasket -kids")
    assert p["brand"] == "Rick Owens" and p["queries"]["poshmark"] == {"brand": "Rick_Owens", "query": "geobasket"}
    assert p["queries"]["yahoojp"]["query"] == "リックオウエンス ジオバスケット"
    assert search.plan_live({}, "nike air max 95")["keywords"] == "air max 95"


def item(i, platform, title, price):
    return {"platform": platform, "id": f"{platform}-{i}", "title": title, "price": price, "url": f"https://x/{platform}/{i}",
            "image": f"https://img/{i}.jpg", "condition": "Used", "extra": "", "size": "", "gender": "", "seller": "s"}


@pytest.fixture
def typed(client, monkeypatch):
    c, db = client
    import app as A
    monkeypatch.setattr(A, "is_admin", lambda: True)
    monkeypatch.setattr(search, "fetch_user_image", lambda u: pytest.fail("no photo is involved"))
    asked = {}
    feeds = {"grailed": [item(1, "Grailed", "Geobasket black", 700), item(2, "Grailed", "Geobasket milk", 350),
                         item(3, "Grailed", "Creatch cargo pants", 40), item(4, "Grailed", "Geobasket laces only", 10),
                         item(5, "Grailed", "Geobasket 1:1 rep", 60)],
             "yahoojp": [item(6, "Yahoo JP", "リックオウエンス ジオバスケット", 330)]}

    def run(name, params):
        asked[name] = params
        return feeds.get(name, [])
    real = search.live_candidates
    monkeypatch.setattr(search, "live_candidates", lambda qf, plan, **k: real(qf, plan, run=run, **k))
    c.asked = asked
    return c


def test_typed_search_page(typed):
    c = typed
    r = c.post("/search", data={"hint": "geobaskt", "mode": "live"})
    h = r.get_data(as_text=True)
    assert r.status_code == 200 and "Showing results for <b>geobasket</b>" in h
    assert c.asked["yahoojp"]["query"] == "リックオウエンス ジオバスケット"
    rows = re.findall(r'<tr class="res" data-sim="([\d.]+)" data-price="([\d.]*)".*?data-best="([\d.-]+)"', h)
    best = [float(b) for *_, b in rows]
    assert best == sorted(best, reverse=True)
    live = [float(p) for _, p, _ in rows]
    assert 350 in live and 700 in live and live.index(350) < live.index(700)
    assert 10 not in live and 60 not in live                       # laces, replica wording
    assert live.index(350) < live.index(330)                       # $330 in Japan costs more delivered than $350 in the US
    assert "Watch this item" in h and "<b>Detected:</b>" not in h and 'alt="query"' not in h


def test_typed_search_filters_modes_and_api(typed):
    c = typed
    j = c.post("/api/search?live=1", data={"hint": "rick owens geobasket", "max_price": "500"}).get_json()
    assert j["mode"] == "text" and j["results"] and all(r["price"] <= 500 for r in j["results"])
    c.asked.clear()
    j = c.post("/api/search", json={"hint": "geobasket"}).get_json()          # stored listings only
    assert not c.asked and {"Rick Owens Geobasket", "Rick Owens Men's Geobasket"} <= {r["title"] for r in j["results"]}
    h = c.post("/search", data={"hint": "geobasket", "mode": "indexed"}).get_data(as_text=True)
    assert not c.asked and "Rick Owens Geobasket" in titles_html(h)
    for empty in ({}, {"hint": "  "}, {"hint": "-kids"}):
        r = c.post("/search", data={**empty, "mode": "live"})
        assert r.status_code == 200 and "Type what you&#39;re looking for" in r.get_data(as_text=True)
    assert c.post("/api/search", json={"hint": ""}).status_code == 400
    h = c.get("/search?hint=prada+loafers").get_data(as_text=True)             # link from the feed: filled in, not run
    assert 'value="prada loafers"' in h and not c.asked


@pytest.mark.parametrize("title,fake", [
    ("Rick Owens　FGMM 　ジオバスケット風厚底スニーカー　opium", True), ("Rick Owens リックオウエンス風 ジオバスケット", True),
    ("リックオウエンス ジオバスケット メガレース 風 スニーカー", True), ("Rick owensジオバスケット似 スニーカー", True),
    ("リックオウエンス ジオバスケット スニーカー", False), ("マルジェラ コットン風合い シャツ", False), ("プラダ ニット 似合う", False)])
def test_lookalikes_never_top_the_cheapest_list(title, fake):
    """Real Yahoo JP / Rakuma titles seen first in the live results: 'X-style' items priced far below the real one."""
    assert search.fake_worded(item(1, "Yahoo JP", title, 49)) is fake
    cheap = [item(i, "Yahoo JP", title, 40 + i) for i in range(20)] + [item(99, "Yahoo JP", "リックオウエンス ジオバスケット", 300)]
    lane = search.select_lane(cheap, search.plan_live({}, "rick owens geobasket") | {"text": "rick owens geobasket"}, 14, set())
    if fake:
        assert lane[0]["price"] == 300          # lookalikes don't use up the marketplace's slots either


@pytest.mark.parametrize("title,brand,q,maker", [
    ("新品☆adidas skateboarding アディダススケートボーディング BW ARMY ADV ジャーマントレーナー 黒xガム SIZE:US8.5(26.5cm).マルジェラ", "Maison Margiela", "margiela gat", "Adidas"),
    ("ジャーマントレーナー　BW SPORT 27cm ドイツ軍 マルジェラ スニーカー ホワイト", "Maison Margiela", "margiela gat", "Army trainer"),
    ("新品未使用GERMAN TRAINER REPRODUCTED EDITION MODEL41サイズ26/26.5cm ジャーマントレーナーマルジェラペイントジャーマン", "Maison Margiela", "margiela gat", "Army trainer"),
    ("adidas マルジェラ ジャーマントレーナー", "Maison Margiela", "adidas margiela", ""),      # asked for
    ("Reebok Maison Margiela Classic Leather Tabi", "Maison Margiela", "margiela", ""),            # real collaboration
    ("adidas Rick Owens Mastodon Pro", "Rick Owens", "rick owens", ""),
    ("Nike x Maison Margiela custom", "Maison Margiela", "margiela", ""),                          # says it is one
    ("ナイキ×マルジェラ スニーカー", "Maison Margiela", "margiela", ""),
    ("Maison Margiela◆22SS/ Replica espadrilles/ジャーマントレーナー/39.5", "Maison Margiela", "margiela gat", ""),
    ("Maison Margiela reproduction of found sneakers", "Maison Margiela", "margiela gat", ""),
    ("메종 마르지엘라 독일군 스니커즈", "Maison Margiela", "margiela gat", "")])
def test_borrowed_brand_names(title, brand, q, maker):
    assert filters.borrowed_brand(title, brand, q) == maker


def test_borrowed_brand_ranks_below_dearer_real_ones():
    rows = [item(1, "Yahoo JP", "adidas BW ARMY ジャーマントレーナー マルジェラ", 85), item(2, "Yahoo JP", "メゾンマルジェラ ジャーマントレーナー", 300)]
    assert [r["price"] for r in search.rank_text(rows, "margiela gat")] == [300, 85]
    assert [facets.match_tier(r, "margiela gat") > 0 for r in rows] == [False, True]


def test_too_cheap_is_never_verified():
    def verdict(price, platform="Bunjang", **kw):
        l = {**item(1, platform, "릭오웬스 지오바스켓", price), "condition": "Not specified", "feat": {"phash": 1, "dhash": 1}, **kw}
        return authenticity.assess([l], {"retail": 1300}, market=457)[l["id"]]
    v = verdict(40)
    assert v["verdict"] == authenticity.REVIEW and "Too cheap to trust" in [r["label"] for r in v["reasons"]]
    assert not authenticity.comp_eligible(v)
    assert verdict(180)["verdict"] == authenticity.VERIFIED
    assert verdict(40, condition="Flawed")["verdict"] == authenticity.VERIFIED          # thrift steals stay possible
    assert verdict(40, platform="2nd Street USA")["verdict"] == authenticity.VERIFIED   # store checks what it sells
    assert verdict(130, condition="New")["verdict"] == authenticity.REVIEW              # never pushed into quarantine by this
