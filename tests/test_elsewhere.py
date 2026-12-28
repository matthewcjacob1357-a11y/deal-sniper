"""'Search there too' links: the current search opened on marketplaces Deal Sniper can't scan. No network."""
import re
from html import unescape
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from dealsniper import elsewhere
from test_filters_and_search_sort import client  # noqa: F401  (fixture)


@pytest.fixture(autouse=True)
def _no_ebay(monkeypatch):
    monkeypatch.delenv("EBAY_CLIENT_ID", raising=False)
    monkeypatch.delenv("EBAY_CLIENT_SECRET", raising=False)


def urls(links):
    return {l["key"]: l["url"] for l in links}


def shown(html):
    """{marketplace key: href} of the buttons on a page."""
    return {k: unescape(u) for k, u in re.findall(r'<a class="btn sec there" data-there="(\w+)" href="([^"]+)"', html)}


def test_us_and_eu_sites_get_the_english_words_and_japanese_sites_the_japanese_ones():
    u = urls(elsewhere.links("tnf nuptse -kids"))
    assert parse_qs(urlparse(u["depop"]).query) == {"q": ["The North Face nuptse"]}
    assert parse_qs(urlparse(u["vinted"]).query) == {"search_text": ["The North Face nuptse"]}
    assert parse_qs(urlparse(u["mercari_jp"]).query) == {"keyword": ["ノースフェイス ヌプシ"], "status": ["on_sale"]}
    assert unquote(urlparse(u["yahoo_fleamarket"]).path) == "/search/ノースフェイス ヌプシ"


def test_words_cannot_break_out_of_the_url():
    for l in elsewhere.links('a/b?c&d#e "x"'):
        p = urlparse(l["url"])
        assert p.scheme == "https" and not p.fragment and '"' not in l["url"]
        assert p.path.count("/") <= 3 and "d" not in parse_qs(p.query)


@pytest.mark.parametrize("text", [None, "", "  ", "-kids"])
def test_nothing_to_search_means_no_links(text):
    assert elsewhere.links(text) == []


def test_ebay_link_goes_away_once_ebay_is_scanned(monkeypatch):
    assert "ebay" in urls(elsewhere.links("geobasket"))
    monkeypatch.setenv("EBAY_CLIENT_ID", "x")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "y")
    assert "ebay" not in urls(elsewhere.links("geobasket"))


def test_watch_text_is_its_item_plus_new_words_typed():
    w = {"name": "Rick Owens Geobasket (v2)", "query": "", "sources": {"poshmark": {"brand": "Rick_Owens", "query": "geobasket"}}}
    assert elsewhere.watch_text(w) == "Rick Owens geobasket"
    assert elsewhere.watch_text(w, "black geobasket -kids") == "Rick Owens geobasket black"
    assert elsewhere.watch_text({"name": "Acronym jackets (all)", "sources": {}}) == "Acronym jackets"


def test_untouched_watch_uses_its_own_japanese_search():
    w = {"name": "x", "sources": {"poshmark": {"brand": "Stone_Island", "query": "shadow project"},
                                  "yahoojp": {"query": "ストーンアイランド シャドウプロジェクト"}}}
    words = {l["key"]: l["query"] for l in elsewhere.for_watch(w)}
    assert words["depop"] == "Stone Island shadow project" and words["mercari_jp"] == "ストーンアイランド シャドウプロジェクト"
    typed = {l["key"]: l["query"] for l in elsewhere.for_watch(w, "jacket")}
    assert "jacket" in typed["depop"] and "ジャケット" in typed["mercari_jp"]


@pytest.mark.parametrize("extra", ["", "&view=gallery", "&view=table"])
def test_feed_and_both_watch_tabs_show_the_buttons(client, extra):
    c, _ = client
    assert parse_qs(urlparse(shown(c.get("/?q=geobasket" + extra).get_data(as_text=True))["depop"]).query)["q"] == ["Rick Owens geobasket"]
    assert not shown(c.get("/?x=1" + extra).get_data(as_text=True))          # no search on the feed: nothing to open
    for tab in ("deals", "flagged"):
        assert "depop" in shown(c.get(f"/watch/1?tab={tab}{extra}").get_data(as_text=True))


def test_buttons_use_the_corrected_spelling(client):
    c, _ = client
    assert "geobasket" in shown(c.get("/?q=geobaskt").get_data(as_text=True))["depop"]


def test_search_page_before_and_after_a_search(client):
    c, _ = client
    assert not shown(c.get("/search").get_data(as_text=True))
    assert "prada" in shown(c.get("/search?hint=prada+loafers").get_data(as_text=True))["depop"].lower()
    h = c.post("/search", data={"hint": "geobaskt", "mode": "indexed"}).get_data(as_text=True)
    assert "geobasket" in shown(h)["depop"] and h.count('data-there="depop"') == 1


def test_json_feeds_carry_the_links(client):
    c, _ = client
    assert "depop" in urls(c.get("/feed.json?q=geobasket").get_json()["elsewhere"])
    assert c.get("/feed.json").get_json()["elsewhere"] == []
    assert c.get("/feed.json?watch=1").get_json()["elsewhere"]
    assert "depop" in urls(c.post("/api/search", json={"hint": "geobasket"}).get_json()["elsewhere"])


def test_saved_page_asks_for_links_as_you_type(client):
    c, _ = client
    assert "/api/elsewhere" in c.get("/saved").get_data(as_text=True)
    j = c.get("/api/elsewhere?q=geobasket").get_json()
    assert "depop" in urls(j["links"]) and shown(j["html"]) == urls(j["links"])
    assert c.get("/api/elsewhere").get_json()["links"] == []


def test_buttons_open_a_new_tab_without_handing_over_the_page(client):
    c, _ = client
    h = c.get("/?q=geobasket").get_data(as_text=True)
    for a in re.findall(r'<a class="btn sec there"[^>]*>', h):
        assert 'target="_blank"' in a and 'rel="noopener noreferrer"' in a
