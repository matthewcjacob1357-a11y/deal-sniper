"""Cross-system size matching: shoes (US men's / US women's / EU / UK / JP cm / KR mm) and clothing numbers
(IT / JP / KR) -> letters, on every surface (feed, watch, feed.json, /search page JS config, /api/search)."""
import json
import re

import pytest

from dealsniper import facets
from dealsniper.facets import is_footwear, size_attr, size_equiv, size_match, size_tokens


def L(title="", size="", platform="", **kw):
    return {"title": title, "size": size, "platform": platform, **kw}


# ---------------------------------------------------------------- parsing
@pytest.mark.parametrize("text,field,want", [
    ("27.5㎝", True, {("cm", "27.5")}),
    ("27センチ", False, {("cm", "27")}),
    ("270mm", True, {("kr", "270")}),
    ("KR 275", True, {("kr", "275")}),
    ("사이즈 270", False, {("kr", "270")}),
    ("270", True, {("kr", "270")}),
    ("95", True, {("", "95")}),
    ("100", True, {("kr", "100")}),
    ("M9 / W10.5", True, {("us", "9"), ("usw", "10.5")}),
    ("US W 8", True, {("usw", "8")}),
    ("W8", True, {("usw", "8")}),
    ("Women's 8.5", True, {("usw", "8.5")}),
    ("W32", True, {("w", "32"), ("", "32")}),                     # still a waist
    ("9号", False, {("jpw", "9")}),
])
def test_new_size_tokens(text, field, want):
    assert size_tokens(text, field) == want


def test_korean_title_mm_only_on_footwear():
    assert size_tokens("릭오웬스 지오바스켓 270", shoe=True) == {("kr", "270")}
    assert size_tokens("릭오웬스 지오바스켓 270") == set()
    assert size_tokens("가격 270,000원", shoe=True) == set()          # prices never read as sizes
    assert size_tokens("Rick Owens 2700 yen tee", shoe=True) == set()


def test_footwear_detection():
    assert is_footwear(L("Rick Owens Geobasket")) and is_footwear(L("リックオウエンス スニーカー"))
    assert is_footwear(L("릭오웬스 지오바스켓")) and is_footwear(L("x", extra="Footwear / Hi-Top Sneakers"))
    assert is_footwear(L("anything", size="27cm"))
    assert not is_footwear(L("Rick Owens bomber jacket")) and not is_footwear(L("bootcut jeans"))


# ---------------------------------------------------------------- shoes
@pytest.mark.parametrize("listing,wanted,ok", [
    (L("Rick Owens Geobasket", "27cm"), "US 9", True),
    (L("Rick Owens Geobasket", "27cm"), "42", True),
    (L("Rick Owens Geobasket", "27cm"), "EU 42", True),
    (L("Rick Owens Geobasket", "27cm"), "UK 8", True),
    (L("Rick Owens Geobasket", "27cm"), "KR 270", True),
    (L("Rick Owens Geobasket", "27cm"), "US 10", False),
    (L("Rick Owens Geobasket", "27cm"), "US 9.5", False),             # a half size off is not a match
    (L("リックオウエンス ジオバスケット 27.5㎝", platform="Yahoo JP"), "US 9.5", True),
    (L("リックオウエンス ジオバスケット 27.5㎝", platform="Yahoo JP"), "43", True),
    (L("릭오웬스 지오바스켓 270", platform="Bunjang"), "EU 42", True),
    (L("릭오웬스 지오바스켓 270", platform="Bunjang"), "US 9", True),
    (L("릭오웬스 지오바스켓 270", platform="Bunjang"), "27cm", True),
    (L("릭오웬스 지오바스켓 270", platform="Bunjang"), "US 11", False),
    (L("Nike Dunk Low", "US 9", "Grailed"), "EU 42", True),
    (L("Nike Dunk Low", "9", "Grailed"), "270", True),
    (L("Nike Dunk Low", "9", "Grailed"), "27.5", False),
    (L("Margiela Tabi boots", "43"), "US 10", True),
    (L("Margiela Tabi boots", "43"), "42", False),                     # same system: exact only
    (L("Nike Dunk Low", "M9 / W10.5"), "US 9", True),
    (L("Nike Dunk Low", "M9 / W10.5"), "W 10.5", True),
    (L("Nike Dunk Low women's", "US 10.5"), "US 9", True),             # women's 10.5 fits like men's 9...
    (L("Nike Dunk Low women's", "US 10.5"), "US 8", False),            # ...not men's 8
    (L("Nike Dunk Low women's", "US 10.5"), "EU 42", True),
    (L("Nike Dunk Low women's", "US 10.5"), "US 10.5", True),          # the number the listing shows still matches
])
def test_shoe_conversion(listing, wanted, ok):
    assert size_match(listing, wanted) is ok


def test_womens_filter_reads_us_as_womens():
    womens = L("Rick Owens women's Ramones", "EU 38")
    mens = L("Rick Owens Geobasket", "EU 42")
    assert size_match(womens, "US 7", "womens") is True               # W7 ~ EU 38
    assert size_match(womens, "US 7") is False                        # men's 7 ~ EU 40
    assert size_match(mens, "US 9", "womens") is False
    assert size_match(mens, "US 9") is True


def test_no_shoe_conversion_without_footwear_context():
    assert size_match(L("", "US 9"), "EU 42") is False                 # could be a dress size
    assert size_match(L("Rick Owens jacket", "42"), "US 9") is False
    assert size_match(L("", "27cm"), "US 9") is True                   # cm / KR mm are always shoe sizes


# ---------------------------------------------------------------- clothing
@pytest.mark.parametrize("listing,wanted,gender,ok", [
    (L("Rick Owens leather jacket", "48"), "M", "", True),
    (L("Rick Owens leather jacket", "IT 50"), "L", "", True),
    (L("Kapital kountry jacket", "2"), "M", "", True),
    (L("Visvim shirt", "JP 3"), "L", "", True),
    (L("스톤아일랜드 자켓 사이즈 100", platform="Bunjang"), "L", "", True),
    (L("Stone Island jacket", "95"), "M", "", True),
    (L("Stone Island jacket", "L"), "KR 100", "", True),               # wanted numbers convert too
    (L("Rick Owens jacket", "M"), "IT 48", "", True),
    (L("Kapital jacket", "M"), "JP 2", "", True),
    (L("원피스", "66", platform="Bunjang", gender="womens"), "M", "womens", True),
    (L("Prada women's blouse", "IT 40"), "S", "womens", True),
    (L("Comme des Garcons women's dress", "9号"), "M", "womens", True),
    (L("Rick Owens pants", "48"), "M", "", False),                    # bottoms: 48 is not converted
    (L("Rick Owens leather jacket", "48"), "L", "", False),
])
def test_clothing_letters(listing, wanted, gender, ok):
    assert size_match(listing, wanted, gender) is ok


# ---------------------------------------------------------------- display + attrs
def test_size_equiv_labels():
    assert size_equiv(L("Rick Owens Geobasket", "27cm")) == "≈ US 9 · EU 42 · UK 8 · KR 270"
    assert size_equiv(L("릭오웬스 지오바스켓 270", platform="Bunjang")) == "≈ US 9 · EU 42 · UK 8 · JP 27 · KR 270"
    assert size_equiv(L("Rick Owens women's Ramones", "EU 38")).startswith("≈ US W 7")
    assert size_equiv(L("Rick Owens leather jacket", "48")) == "≈ M"
    assert size_equiv(L("Rick Owens tee", "M")) == ""
    assert size_equiv(L("Rick Owens jacket")) == ""


def test_size_attr_carries_foot_length():
    a = size_attr(L("Rick Owens Geobasket", "27cm"))
    assert "cm:27" in a.split() and "fc:cm:27" in a.split()
    assert "m" in size_attr(L("Rick Owens jacket", "48")).split()


def test_js_config_matches_python_tables():
    cfg = json.loads(json.dumps(facets.js_config()))
    assert cfg["shoe"]["eu"] == [0.8, -6.6, 34, 50] and cfg["tol"] == facets.SHOE_TOL
    assert cfg["mens"]["kr"]["95"] == "M" and cfg["womens"]["kr"]["66"] == "M"


# ---------------------------------------------------------------- every surface
ROWS = [
    (1, "Rick Owens Geobasket", "EU 42", "Grailed"),
    (2, "リックオウエンス ジオバスケット 27cm", "", "Yahoo JP"),
    (3, "릭오웬스 지오바스켓 270", "", "Bunjang"),
    (4, "Rick Owens Geobasket", "EU 45", "Grailed"),
    (5, "Rick Owens leather jacket", "48", "VSP"),
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    import time
    from tests.test_filters_and_search_sort import listing_rec
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "s.db"))
    import importlib, app as appmod
    importlib.reload(appmod)
    now = time.time()
    with db.conn() as c:
        c.execute("UPDATE watches SET last_scan=? WHERE id=1", (now,))
        for i, t, sz, plat in ROWS:
            rec = {**listing_rec(1, i, t, 200 + i, plat, sz), "first_seen": now, "last_seen": now}
            c.execute(f"INSERT INTO listings ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client(), 1


def test_feed_json_finds_jp_and_kr_listings_by_us_size(client):
    c, _ = client
    j = c.get("/feed.json?size=US 9").get_json()
    titles = {d["title"] for d in j["deals"]}
    assert titles == {"Rick Owens Geobasket", "リックオウエンス ジオバスケット 27cm", "릭오웬스 지오바스켓 270"}
    assert all(d["size_eq"] for d in j["deals"])
    assert {d["title"] for d in c.get("/feed.json?size=M").get_json()["deals"]} == {"Rick Owens leather jacket"}


@pytest.mark.parametrize("path", ["/?size=US+9", "/?size=US+9&view=table", "/watch/{wid}?size=US+9", "/watch/{wid}?size=US+9&view=table"])
def test_html_surfaces_filter_and_show_conversion(client, path):
    c, wid = client
    html = c.get(path.format(wid=wid)).get_data(as_text=True)
    assert "지오바스켓" in html and "ジオバスケット" in html and "size EU 45" not in html
    assert 'class="szeq"' in html and "≈ US 9" in html


def test_saved_payload_has_conversion(client):
    c, _ = client
    html = c.get("/").get_data(as_text=True)
    datas = [json.loads(__import__("html").unescape(m)) for m in re.findall(r'data-l="([^"]*)"', html)]
    assert any(d.get("size_eq") == "≈ M" for d in datas)
    assert "size_eq" in c.get("/saved").get_data(as_text=True)
