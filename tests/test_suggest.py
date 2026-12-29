"""Search-bar autofill: the word list (/api/suggest), the inputs that use it on every surface, and the browser ranking."""
import json, os, re, shutil, subprocess

import pytest

from dealsniper import suggest
from test_filters_and_search_sort import client  # noqa: F401  (fixture)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_vocabulary_has_brands_short_and_japanese_names_models_and_garments():
    v = suggest.vocabulary()
    by = {i["t"]: i for i in v}
    assert by["The North Face"]["k"] == "brand" and "tnf" in by["The North Face"]["a"]
    assert "コムデギャルソン" in by["Comme des Garçons"]["a"] and "cdg" in by["Comme des Garçons"]["a"]
    assert by["Rick Owens geobasket"]["k"] == "model" and by["Rick Owens geobasket"]["b"] == "Rick Owens"
    assert "geobasket" not in by["Rick Owens"]["a"]          # a model name is its own suggestion, not the brand's
    assert by["hoodie"]["k"] == "item"
    assert len({(i["k"], i["t"]) for i in v}) == len(v)


def test_api_lists_words_with_live_counts_and_watches(client):
    c, _ = client
    r = c.get("/api/suggest")
    j = r.get_json()
    assert r.status_code == 200 and "max-age" in r.headers["Cache-Control"]
    assert j["items"] and all({"t", "k", "a", "n"} <= set(i) for i in j["items"])
    assert any(i["n"] > 0 for i in j["items"])                # counted from the current deals
    assert j["watches"] and {"t", "id", "a"} <= set(j["watches"][0]) and j["after"]


@pytest.mark.parametrize("url,want", [("/", 'id="f-q"'), ("/?view=table", 'id="f-q"'), ("/watch/1?tab=deals", 'id="f-q"'),
                                      ("/watch/1?tab=flagged", 'id="f-q"'), ("/search", 'id="vs-hint"'), ("/saved", 'id="sv-q"')])
def test_every_search_box_has_autofill(client, url, want):
    c, _ = client
    h = c.get(url).get_data(as_text=True)
    box = re.search(r"<input " + want + r"[^>]*>", h).group(0)
    assert 'data-suggest="' in box and "/api/suggest" in h and "window.DSSuggest" in h


def test_search_results_filter_has_autofill(client):
    c, _ = client
    h = c.post("/search", data={"hint": "geobasket", "mode": "indexed"}).get_data(as_text=True)
    assert 'data-suggest="filter"' in re.search(r'<input id="c-q"[^>]*>', h).group(0)


def test_also_search_on_buttons_are_gone(client):
    c, _ = client
    for url in ("/?q=geobasket", "/watch/1", "/search?hint=prada", "/saved"):
        h = c.get(url).get_data(as_text=True)
        assert "Also search on" not in h and "data-there" not in h
    assert "elsewhere" not in c.get("/feed.json?q=geobasket").get_json()
    assert c.get("/api/elsewhere").status_code == 404


def _rank(cases):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    src = open(os.path.join(HERE, "templates", "_suggest.html"), encoding="utf-8").read()
    js = re.search(r"<script>(.*)</script>", src, re.S).group(1).replace('{{ url_for("api_suggest") }}', "/x").replace(
        '{{ url_for("watch", wid=0) }}', "/watch/0")
    js = ("var store={};var localStorage={getItem:function(k){return store[k]||null},setItem:function(k,v){store[k]=v},removeItem:function(){}};"
          "var window={},document={readyState:'complete',querySelectorAll:function(){return[]}};" + js +
          ";var I=JSON.parse(require('fs').readFileSync(0,'utf8'));process.stdout.write(JSON.stringify("
          "I.q.map(function(q){return window.DSSuggest.rank(q,I.d).map(function(o){return [o.kind,o.fill]})})))")
    d = suggest.payload([{"id": 3, "name": "Rick Owens Ramones", "query": "ramones"}])
    out = subprocess.run([node, "-e", js], input=json.dumps({"q": [c[0] for c in cases], "d": d}), capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-800:]
    return dict(zip([c[0] for c in cases], json.loads(out.stdout)))


def test_browser_ranking():
    cases = [("rick", ("brand", "Rick Owens")), ("balenciga", ("brand", "Balenciaga")), ("tnf", ("brand", "The North Face")),
             ("geob", ("model", "Rick Owens geobasket")),
             ("rick owens jac", ("item", "Rick Owens jacket")), ("ramo", ("watch", "Rick Owens Ramones")),
             ("hood", ("item", "hoodie")), ("アークテリクス", ("brand", "Arc'teryx"))]
    got = _rank(cases)
    for q, want in cases:
        assert got[q] and got[q][0] == list(want), (q, got[q][:3])
    assert all(len(v) <= 8 for v in got.values())
    after = _rank([("rick owens ", None)])["rick owens "]
    assert after[0][0] == "model" and ["item", "Rick Owens jacket"] in after and ["brand", "Rick Owens"] not in after
