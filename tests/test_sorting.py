import json, os, sys, time
from urllib.parse import parse_qs, urlparse
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

from dealsniper import sorting
from dealsniper.sorting import COLUMNS, parse, sort_rows

KEYS = ["price", "resale", "under", "net", "authenticity", "score"]


def row(i, price, market, discount, net, auth, score):
    return {"id": i, "price": price, "auth_score": auth, "score": score,
            "math": {"market": market, "discount": discount, "net_profit": net, "roi": None}}


ROWS = [
    row(1, 300, 500, 0.40, 90, 80, 70),
    row(2, None, 420, None, -10, 55, None),      # missing price, under, score
    row(3, 120, None, 0.10, None, None, 40),     # missing resale, net, authenticity
    row(4, 450, 600, 0.25, 60, 95, 85),
    row(5, 200, 420, 0.52, 150, 70, 90),
    row(6, 380, 500, None, 20, 60, 50),
]
FIELD = {"price": lambda r: r["price"], "resale": lambda r: r["math"]["market"],
         "under": lambda r: r["math"]["discount"], "net": lambda r: r["math"]["net_profit"],
         "authenticity": lambda r: r["auth_score"], "score": lambda r: r["score"]}


def test_all_six_keys_exist():
    assert list(COLUMNS) == KEYS + ["ends"]   # + Ending soon (live auctions; tested in test_auctions.py)


@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("d", ["asc", "desc"])
def test_sort_each_key_both_directions_missing_last(key, d):
    out = sort_rows(ROWS, key, d)
    vals = [FIELD[key](r) for r in out]
    present = [v for v in vals if v is not None]
    assert present == sorted(present, reverse=(d == "desc"))
    n_missing = sum(1 for r in ROWS if FIELD[key](r) is None)
    assert n_missing >= 1
    assert all(v is None for v in vals[len(vals) - n_missing:])
    assert len(out) == len(ROWS)


def test_default_directions_and_parse():
    assert parse({"sort": "price"}) == ("price", "asc")
    for k in KEYS[1:]:
        assert parse({"sort": k}) == (k, "desc")
    assert parse({"sort": "price", "dir": "desc"}) == ("price", "desc")
    assert parse({"sort": "score", "dir": "asc"}) == ("score", "asc")
    assert parse({"sort": "bogus"}) == (None, None)
    assert parse({}) == (None, None)
    assert sort_rows(ROWS, None, None) == ROWS


def test_header_toggle_and_preserved_params():
    from werkzeug.datastructures import MultiDict
    args = MultiDict([("niche", "footwear")])
    h = sorting.header("price", None, None, "/", args)
    q = parse_qs(urlparse(h["href"]).query)
    assert q == {"niche": ["footwear"], "sort": ["price"], "dir": ["asc"]} and not h["active"]
    h = sorting.header("net", None, None, "/watch/3", MultiDict([("tab", "flagged")]))
    assert parse_qs(urlparse(h["href"]).query) == {"tab": ["flagged"], "sort": ["net"], "dir": ["desc"]}
    h = sorting.header("net", "net", "desc", "/watch/3", MultiDict([("tab", "flagged"), ("sort", "net"), ("dir", "desc")]))
    assert h["active"] and h["arrow"] == "▼"
    assert parse_qs(urlparse(h["href"]).query) == {"tab": ["flagged"], "sort": ["net"], "dir": ["asc"]}


# ---------------------------------------------------------------- app-level
@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "s.db"))
    import importlib, app as appmod
    importlib.reload(appmod)
    now = time.time()
    with db.conn() as c:
        c.execute("UPDATE watches SET last_scan=? WHERE id=1", (now,))
        cols = [r["name"] for r in c.execute("PRAGMA table_info(listings)").fetchall()]
        verdicts = {"1": "Verified Lead", "3": "Verified Lead", "4": "Verified Lead", "5": "Verified Lead",
                    "2": "Quarantined: Likely Fake", "6": "Filtered: Noise"}
        for r in ROWS:
            rec = {"watch_id": 1, "platform": "Grailed", "id": f"x{r['id']}", "title": f"item {r['id']}",
                   "url": f"https://example.com/{r['id']}", "price": r["price"], "score": r["score"],
                   "auth_score": r["auth_score"], "verdict": verdicts[str(r["id"])], "ok": 1,
                   "math": json.dumps(r["math"]), "reasons": "[]", "first_seen": now, "last_seen": now}
            rec = {k: v for k, v in rec.items() if k in cols}
            c.execute(f"INSERT INTO listings ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client(), db


def _rows_from_html(html, cols):
    """Extract the sort-column cells from each data row."""
    import re
    body = html.split("<table>", 1)[1]
    out = []
    for tr in re.findall(r"<tr>(.*?)</tr>", body, re.S)[1:]:
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < cols:
            continue
        out.append(tds)
    return out


def _parse_cell(s):
    import re
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.split("(n=")[0].split("ROI")[0]
    m = re.search(r"-?\$?(-?[\d,]+)%?", s.replace("-$", "-"))
    if "—" in s and not m:
        return None
    return float(m.group(1).replace(",", "")) if m else None


@pytest.mark.parametrize("key,col", [("price", 2), ("resale", 4), ("under", 5), ("net", 6), ("authenticity", 7), ("score", 8)])
@pytest.mark.parametrize("d", ["asc", "desc"])
@pytest.mark.parametrize("path", ["/?niche=footwear&", "/watch/1?tab=deals&", "/watch/1?tab=flagged&"])
def test_pages_sort(client, key, col, d, path):
    c, _ = client
    r = c.get(f"{path}sort={key}&dir={d}")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    rows = _rows_from_html(html, 9)   # + the Ends column (live auctions)
    assert rows, "no rows rendered"
    vals = [_parse_cell(tds[col]) for tds in rows]
    present = [v for v in vals if v is not None]
    if key == "authenticity":  # cell reads "Verified Lead · 80/100"
        import re
        vals = []
        for tds in rows:
            m = re.search(r"(\d+)/100", tds[col])
            vals.append(float(m.group(1)) if m else None)
        present = [v for v in vals if v is not None]
    assert present == sorted(present, reverse=(d == "desc")), (path, key, d, vals)
    assert all(v is None for v in vals[len(present):])
    # all six headers are links and the active one shows its arrow
    for k in KEYS:
        assert f"sort={k}" in html
    assert ("▲" if d == "asc" else "▼") in html
    if "niche" in path:
        assert "niche=footwear" in html
    if "tab=flagged" in path:
        assert "tab=flagged&amp;sort=" in html


def test_feed_json_sort(client):
    c, _ = client
    for key in KEYS:
        for d in ("asc", "desc"):
            j = c.get(f"/feed.json?sort={key}&dir={d}").get_json()
            assert j["sort"] == key and j["dir"] == d
            vals = [sorting.value(x, key) for x in j["deals"]]
            present = [v for v in vals if v is not None]
            assert present == sorted(present, reverse=(d == "desc"))
            assert all(v is None for v in vals[len(present):])
