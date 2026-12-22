"""Automatic English translation (JP/KR -> EN) across the whole site. No network: the remote endpoint is faked."""
import json, os, re, sys, time, urllib.error, urllib.parse
from html import unescape
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

from dealsniper import db, facets, scan, search, translate as T
from test_filters_and_search_sort import client, search_app, make_cand, titles_html  # noqa: F401  (fixtures + helpers)

DICT = {
    "ストーンアイランド メンズ ジャケット": "Stone Island Men's Jacket",
    "リック・オウエンス メンズ スウェット M": "Rick Owens Men's Sweatshirt M",
    "스톤아일랜드 여성 자켓": "Stone Island Women's Jacket",
    "マルジェラ　ジャーマントレーナー　42": "Margiela German Trainer 42",
    "ラモーンズ レザー コート": "Ramones leather coat",
    "ステューシー ナイロンジャケット": "Stussy nylon jacket",
}


PRE = {re.sub(r"\s+", " ", T._pre(k)).strip(): v for k, v in DICT.items()}   # what the endpoint actually receives (brands pinned)


@pytest.fixture(autouse=True)
def _tmp_db(request, tmp_path, monkeypatch):
    """Tests that don't use the `client` fixture still need a throw-away DB (never the dev data/ one)."""
    if "client" in request.fixturenames or "search_app" in request.fixturenames or "jp" in request.fixturenames:
        return
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    db.init()


class Fake:
    """Stands in for the Google endpoints; records every request so tests can assert batching / language grouping."""
    def __init__(self, mode="ok"):
        self.calls, self.mode = [], mode

    def __call__(self, texts, sl, timeout):
        self.calls.append((sl, list(texts)))
        if self.mode == "429":
            raise urllib.error.HTTPError("https://x", 429, "Too Many Requests", {}, None)
        if self.mode == "boom":
            raise TimeoutError("slow")
        if self.mode == "short":      # multi-title batches come back with the wrong count, single titles time out
            if len(texts) == 1:
                raise TimeoutError("slow")
            return ["only one"]
        if self.mode == "short_big" and len(texts) > 2:
            return ["only one"]
        return [PRE.get(re.sub(r"\s+", " ", t).strip(), "Translated " + re.sub(r"[^\x00-\x7f]+", "", t).strip() or "x") for t in texts]


@pytest.fixture
def remote(monkeypatch):
    fake = Fake()
    monkeypatch.setattr(T, "REMOTE", True)
    monkeypatch.setattr(T, "MIN_GAP", 0)
    monkeypatch.setattr(T, "ENDPOINTS", (fake,))
    return fake


# ---------------------------------------------------------------- detection
@pytest.mark.parametrize("text,want", [
    ("Rick Owens Geobasket 42", False), ("", False), (None, False), ("Maison Margiela Tabi", False), ("Acne Studios — Café", False),
    ("リックオウエンス", True), ("Margielaマルジェラ", True), ("新品", True), ("스톤아일랜드 자켓", True), ("Stone Island 자켓 L", True),
    ("Куртка Stone Island", True), ("Rick Owens 黒 M", True), ("ｶﾞﾙｿﾝ", True), ("Size 42 / 26.5cm", False),
])
def test_needs_translation(text, want):
    assert T.needs_translation(text) is want


def test_source_lang_groups():
    assert T.source_lang("스톤아일랜드 자켓") == "ko" and T.source_lang("ストーンアイランド ジャケット") == "ja"
    assert T.source_lang("黒") == "auto" and T.source_lang("Stone Island 자켓 ジャケット") == "ko"


# ---------------------------------------------------------------- dictionary: conditions, glossary, cleanup
@pytest.mark.parametrize("raw,want", [
    ("新品・未使用", "New"), ("新品、未使用", "New"), ("未使用に近い", "Like new"), ("目立った傷や汚れなし", "Good"),
    ("やや傷や汚れあり", "Fair"), ("傷や汚れあり", "Worn"), ("全体的に状態が悪い", "Poor"),
    ("새상품", "New"), ("사용감 적음", "Like new"), ("사용감 많음", "Worn"), ("거의 새것", "Like new"),
    ("Used", "Used"), ("Gently used", "Gently used"), ("", ""), (None, None),
])
def test_translate_condition(raw, want):
    assert T.translate_condition(raw) == want


def test_translate_condition_unknown_uses_default():
    assert T.translate_condition("謎の状態", "Not specified") == "Not specified"
    assert T.translate_condition("謎の状態") is None


def test_clean_text_fixes_artifacts_without_touching_numbers():
    assert T.clean_text("Maison  Margiela Margiela German Trainer ( 42 ) ,size 36") == "Maison Margiela German Trainer (42),size 36"
    assert T.clean_text("Maison Margiela (Maison Margiela) REPRICA") == "Maison Margiela REPRICA"
    assert T.clean_text("ＳＴＯＮＥ　ＩＳＬＡＮＤ　４２") == "STONE ISLAND 42"
    for keep in ("S39WS0097 Size 36 Approx. 23cm", "26.5 PS0906 43", "XL 2 2 42 42"):
        assert T.clean_text(keep) == keep


def test_glossary_fallback_translates_brand_garment_colour():
    assert T.glossary_translate("ストーンアイランド メンズ ジャケット") == "Stone Island men's jacket"
    assert T.glossary_translate("マルジェラ　ジャーマントレーナー　42") == "Margiela German Trainer 42"
    assert T.glossary_translate("(37) 메종 마르지엘라 레플리카 독일군 스니커즈").startswith("(37) Maison Margiela")
    assert "black" in T.glossary_translate("ステューシー ブラック ナイロンジャケット M")
    assert T.glossary_translate("謎謎謎") == ""


# ---------------------------------------------------------------- translate_batch
def test_english_titles_cost_nothing(remote):
    r = T.translate_batch(["Rick Owens Geobasket", "Stone Island 42", ""])
    assert r == {} and remote.calls == []


def test_batch_groups_by_language_and_caches_in_memory(remote):
    ja = ["ストーンアイランド メンズ ジャケット", "ラモーンズ レザー コート"]
    ko = ["스톤아일랜드 여성 자켓"]
    r = T.translate_batch(ja + ko + ["Plain English"], db=db)
    assert r["ストーンアイランド メンズ ジャケット"] == "Stone Island Men's Jacket" and r["스톤아일랜드 여성 자켓"] == "Stone Island Women's Jacket"
    assert len(remote.calls) == 2 and {c[0] for c in remote.calls} == {"ja", "ko"} and r.remote == 2
    assert "Plain English" not in r and not r.fallback
    n = len(remote.calls)
    assert T.translate_batch(ja + ko, db=db) == r and len(remote.calls) == n          # memory LRU: instant, no request


def test_batch_size_is_capped(remote, monkeypatch):
    monkeypatch.setattr(T, "BATCH", 20)
    titles = [f"リック {i} ジャケット" for i in range(45)]
    r = T.translate_batch(titles, db=db, timeout=30)
    assert len(r) == 45 and [len(c[1]) for c in remote.calls] == [20, 20, 5]


def test_db_cache_survives_memory_reset(remote):
    t = "ストーンアイランド メンズ ジャケット"
    T.translate_batch([t], db=db)
    with db.conn() as c:
        assert c.execute("SELECT en FROM translations WHERE src=?", (t,)).fetchone()["en"] == "Stone Island Men's Jacket"
    T.MEM.clear()
    n = len(remote.calls)
    assert T.translate_batch([t], db=db)[t] == "Stone Island Men's Jacket" and len(remote.calls) == n   # served from Postgres/SQLite
    assert len(T.MEM) == 1                                                                              # ...and promoted to memory


def test_memory_cache_is_bounded(monkeypatch):
    lru = T._LRU(3)
    for i in range(10):
        lru.put(str(i), "x")
    assert len(lru) == 3 and lru.get("9") and lru.get("0") is None
    assert T.LRU_MAX == 2000


def test_outage_falls_back_to_glossary_and_never_caches_it(remote):
    remote.mode = "boom"
    t = "ストーンアイランド メンズ ジャケット"
    r = T.translate_batch([t, "謎謎謎"], db=db)                   # never raises
    assert r[t] == "Stone Island men's jacket" and t in r.fallback and "謎謎謎" not in r
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM translations").fetchone()["n"] == 0
    remote.mode = "ok"
    assert T.translate_batch([t], db=db)[t] == "Stone Island Men's Jacket"   # the real translation replaces it later


def test_rate_limit_cools_down_then_skips_remote(remote):
    remote.mode = "429"
    r = T.translate_batch(["ストーンアイランド メンズ ジャケット"], db=db)
    assert T.cooling() and r.fallback and len(remote.calls) == 1
    T.translate_batch(["ラモーンズ レザー コート"], db=db)
    assert len(remote.calls) == 1                                    # cooling down: no request at all, page stays fast


def test_provider_chain_falls_through_and_remembers_health(monkeypatch):
    bad, good = Fake("429"), Fake()
    bad.__name__, good.__name__ = "google_blocked", "second_provider"
    monkeypatch.setattr(T, "REMOTE", True)
    monkeypatch.setattr(T, "MIN_GAP", 0)
    monkeypatch.setattr(T, "ENDPOINTS", (bad, good))
    t = "ストーンアイランド メンズ ジャケット"
    assert T.translate_batch([t], db=db)[t] == "Stone Island Men's Jacket"
    assert len(bad.calls) == 1 and len(good.calls) == 1 and not T.cooling()          # only ONE provider is cooling
    T.translate_batch(["ラモーンズ レザー コート"], db=db)
    assert len(bad.calls) == 1 and len(good.calls) == 2                                # the blocked provider is skipped, no wasted wait
    st = T.provider_status()
    assert st["google_blocked"]["last"] == "HTTP 429" and st["google_blocked"]["cool_s"] > 0 and st["second_provider"]["ok"] == 2
    good.mode = "429"
    T.translate_batch(["ステューシー ナイロンジャケット"], db=db)
    assert T.cooling()                                                                  # everyone cooling -> remote skipped


def test_mymemory_provider_parses_quota_and_confidence(monkeypatch):
    seq = iter([json.dumps({"responseData": {"translatedText": "Stussy &amp; Co jacket", "match": 0.85}, "responseStatus": 200}),
                json.dumps({"responseData": {"translatedText": "junk", "match": 0.2}, "responseStatus": 200}),
                json.dumps({"responseData": {"translatedText": "MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS FOR TODAY", "match": 0},
                            "quotaFinished": True, "responseStatus": 200})])
    monkeypatch.setattr(T, "_http", lambda *a, **k: next(seq))
    monkeypatch.setattr(T.time, "sleep", lambda s: None)
    assert T.mymemory(["ステューシー ジャケット", "謎"], "ja", 5) == ["Stussy & Co jacket", None]
    with pytest.raises(T._Quota):
        T.mymemory(["ステューシー ジャケット"], "ja", 5)


def test_mozhi_provider_batches_in_chunks_and_checks_count(monkeypatch):
    urls = []
    def fake_http(url, data, timeout, headers=None):
        urls.append(url)
        n = len(urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["text"][0].split("\n"))
        return json.dumps({"translated-text": "\n".join(f"EN {i} " for i in range(n))})
    monkeypatch.setattr(T, "_http", fake_http)
    out = T.mozhi([f"ジャケット{i}" for i in range(19)], "ja", 10)
    assert len(out) == 19 and len(urls) == 3 and out[0] == "EN 0"               # 8 + 8 + 3 titles
    monkeypatch.setattr(T, "_http", lambda *a, **k: json.dumps({"translated-text": "just one"}))
    with pytest.raises(T._Remote):
        T.mozhi(["a１", "b２"], "ja", 5)


def test_count_mismatch_splits_batch_then_falls_back(remote):
    remote.mode = "short_big"
    titles = ["ストーンアイランド メンズ ジャケット", "ラモーンズ レザー コート", "ステューシー ナイロンジャケット", "マルジェラ　ジャーマントレーナー　42"]
    r = T.translate_batch(titles, db=db, timeout=30)
    assert [len(c[1]) for c in remote.calls] == [4, 2, 2] and len(r) == 4 and not r.fallback
    remote.mode, remote.calls[:] = "short", []
    T.MEM.clear()
    with db.conn() as c:
        c.execute("DELETE FROM translations")
    r = T.translate_batch(titles[:2], db=db, timeout=30)
    assert len(r) == 2 and set(r) == set(titles[:2]) and r.fallback == set(titles[:2])   # glossary, no crash


def test_deadline_is_respected(remote, monkeypatch):
    monkeypatch.setattr(T, "MIN_GAP", 5)
    T._state["last"] = time.time()
    t0 = time.time()
    r = T.translate_batch(["ストーンアイランド メンズ ジャケット"], db=db, timeout=0.6)
    assert time.time() - t0 < 2 and r.fallback


def test_disabled_remote_is_cache_only(monkeypatch):
    monkeypatch.setattr(T, "REMOTE", False)
    assert T.translate_batch(["ストーンアイランド メンズ ジャケット"], db=db) == {}
    with db.conn() as c:
        c.execute("INSERT INTO translations(src,en,updated_at) VALUES(?,?,?)", ("ストーンアイランド メンズ ジャケット", "Cached EN", 1.0))
    assert T.translate_batch(["ストーンアイランド メンズ ジャケット"], db=db) == {"ストーンアイランド メンズ ジャケット": "Cached EN"}


def test_annotate_and_display_helpers(remote):
    rows = [{"title": "ストーンアイランド メンズ ジャケット"}, {"title": "Stone Island jacket"}, {"title": "x", "title_en": "keep"}]
    T.annotate(rows, db=db)
    assert rows[0]["title_en"] == "Stone Island Men's Jacket" and rows[1]["title_en"] == "Stone Island jacket" and rows[2]["title_en"] == "keep"
    assert T.is_translated(rows[0]) and not T.is_translated(rows[1])
    assert T.display_title(rows[0]) == "Stone Island Men's Jacket" and T.display_title(rows[0], on=False) == rows[0]["title"]
    assert T.display_title({"title": "abc"}) == "abc"


# ---------------------------------------------------------------- DB schema
def test_schema_has_translations_table_and_title_en(client):
    _, d = client
    with d.conn() as c:
        assert "title_en" in [r["name"] for r in c.execute("PRAGMA table_info(listings)").fetchall()]
        assert [r["name"] for r in c.execute("PRAGMA table_info(translations)").fetchall()] == ["src", "en", "updated_at"]
    d.init()   # migration is idempotent
    d.init()


# ---------------------------------------------------------------- scan
def L(i, title, price=100, cond="Not specified", platform="Rakuma"):
    return {"platform": platform, "id": i, "title": title, "price": price, "shipping": 0, "currency": "USD", "condition": cond,
            "url": f"https://e.com/{i}", "image": "", "seller": "s" + i, "location": "", "listed_at": "", "size": "", "extra": ""}


def test_scan_stores_title_en_and_translates_conditions(client, remote):
    _, d = client
    w = d.get_watch(1)
    scan.run_watch(w, send_alerts=False, analyse_images=False, listings=[
        L("a1", "ストーンアイランド メンズ ジャケット", cond="新品・未使用"), L("a2", "스톤아일랜드 여성 자켓", cond="사용감 많음"),
        L("a3", "Rick Owens English Title")])
    with d.conn() as c:
        rows = {r["id"]: r for r in c.execute("SELECT * FROM listings WHERE id IN ('a1','a2','a3')").fetchall()}
    assert rows["a1"]["title_en"] == "Stone Island Men's Jacket" and rows["a1"]["title"] == "ストーンアイランド メンズ ジャケット"
    assert rows["a2"]["title_en"] == "Stone Island Women's Jacket"
    assert rows["a3"]["title_en"] == "Rick Owens English Title"
    assert rows["a1"]["condition"] == "New" and rows["a2"]["condition"] == "Worn"
    assert rows["a1"]["gender"] == "mens" and rows["a2"]["gender"] == "womens"      # original-language keywords still drive gender
    n = len(remote.calls)
    scan.run_watch(d.get_watch(1), send_alerts=False, analyse_images=False, listings=[L("a1", "ストーンアイランド メンズ ジャケット")])
    assert len(remote.calls) == n                                                    # re-scan: cache hit, zero requests


def test_dedupe_keeps_distinct_japanese_titles_at_the_same_price():
    a, b = L("d1", "ストーンアイランド メンズ ジャケット"), L("d2", "ラモーンズ レザー コート")
    assert [l["id"] for l in scan.dedupe([a, b])] == ["d1", "d2"]
    assert [l["id"] for l in scan.dedupe([a, dict(L("d3", "ストーンアイランド メンズ ジャケット"))])] == ["d1"]   # a real cross-post still collapses


def test_scan_survives_translation_outage(client, remote):
    _, d = client
    remote.mode = "boom"
    res = scan.run_watch(d.get_watch(1), send_alerts=False, analyse_images=False, listings=[L("b1", "ストーンアイランド メンズ ジャケット")])
    assert res["fetched"] == 1
    with d.conn() as c:
        assert c.execute("SELECT title_en FROM listings WHERE id='b1'").fetchone()["title_en"] == ""     # backfill fills it later


def test_must_include_matches_translated_title(client, remote):
    _, d = client
    from dealsniper import filters
    watch = {"must_include": "jacket", "exclude": "", "sources": {}}
    jp = {"title": "ストーンアイランド メンズ ジャケット", "price": 100}
    assert filters.classify(jp, watch) == (False, "not the item")
    assert filters.classify({**jp, "title_en": "Stone Island Men's Jacket"}, watch)[0]
    assert filters.classify({**jp, "title_en": "Stone Island Men's Jacket"}, {**watch, "exclude": "stone"})[1] == "excluded term 'stone'"


# ---------------------------------------------------------------- backfill
def test_backfill_translates_existing_rows_in_small_batches(client, remote):
    _, d = client
    with d.conn() as c:
        c.execute("UPDATE listings SET title_en=''")
    n, pending = T.backfill_step(d, limit=20)
    assert n == 1 and pending == 0
    with d.conn() as c:
        row7 = c.execute("SELECT title, title_en FROM listings WHERE id='fx7'").fetchone()
        eng = c.execute("SELECT title, title_en FROM listings WHERE id='fx1'").fetchone()
        assert c.execute("SELECT COUNT(*) AS n FROM listings WHERE title_en='' OR title_en IS NULL").fetchone()["n"] == 0
    assert row7["title_en"] == "Rick Owens Men's Sweatshirt M" and eng["title_en"] == eng["title"]
    assert T.backfill_step(d) == (0, 0)


def test_backfill_outage_does_not_crash_or_store_junk(client, remote):
    _, d = client
    remote.mode = "boom"
    with d.conn() as c:
        c.execute("UPDATE listings SET title_en=''")
    n, pending = T.backfill_step(d)
    assert n == 0 and pending == 1
    with d.conn() as c:
        assert c.execute("SELECT title_en FROM listings WHERE id='fx7'").fetchone()["title_en"] == ""


def test_backfill_loop_pauses_for_searches(client, remote):
    _, d = client
    paused, steps = [True, True, False], []
    class Stop(Exception):
        pass
    def sleeper(s):
        steps.append(s)
        if len(steps) > 6:
            raise Stop
    with d.conn() as c:
        c.execute("UPDATE listings SET title_en=''")
    with pytest.raises(Stop):
        T.backfill_loop(d, should_pause=lambda: paused.pop(0) if paused else False, sleep=sleeper, start_delay=0, pause=0.1, idle=7)
    assert steps[:3] == [0, 2, 2] and 7 in steps          # waited out the 'search running' flag, then worked, then idled


# ---------------------------------------------------------------- site-wide rendering (parity)
@pytest.fixture
def jp(client):
    c, d = client
    with d.conn() as cx:
        cx.execute("UPDATE listings SET title_en=? WHERE id='fx7'", ("Rick Owens Men's Sweatshirt M",))
        rec = {"watch_id": 1, "id": "fx20", "platform": "Bunjang", "title": "스톤아일랜드 여성 자켓", "title_en": "Stone Island Women's Jacket",
               "price": 99, "score": 40, "auth_score": 80, "verdict": "Verified Lead", "ok": 1, "size": "", "gender": "womens",
               "url": "https://e.com/20", "condition": "Used", "first_seen": time.time(), "last_seen": time.time(),
               "math": json.dumps({"market": 200, "discount": .5, "net_profit": 40, "roi": 0.4, "sell_on": "grailed", "comps": 5}), "reasons": "[]"}
        cx.execute(f"INSERT INTO listings ({','.join(rec)}) VALUES ({','.join('?' * len(rec))})", list(rec.values()))
    return c, d


def shown(html):
    return titles_html(html)


@pytest.mark.parametrize("view", ["gallery", "table"])
def test_feed_and_watch_pages_show_english(jp, view):
    c, _ = jp
    c.set_cookie("ds_view", view)
    for url in ("/", "/watch/1"):
        h = c.get(url).get_data(as_text=True)
        t = shown(h)
        assert "Rick Owens Men's Sweatshirt M" in t and "Stone Island Women's Jacket" in t, url
        assert "リック・オウエンス メンズ スウェット M" not in t and "스톤아일랜드 여성 자켓" not in t, url
        assert 'class="pill tr"' in h and "Original: リック・オウエンス メンズ スウェット M" in unescape(h)      # EN pill + original in tooltip
        assert "Rick Owens Geobasket" in t                                                                      # English listings unchanged
    assert shown(c.get("/watch/1?tab=flagged").get_data(as_text=True)) >= {"Rick Owens fake tee"}


def test_untranslated_row_falls_back_to_original_without_pill(client):
    c, _ = client
    h = c.get("/").get_data(as_text=True)
    assert "リック・オウエンス メンズ スウェット M" in shown(h) and 'class="pill tr"' not in h


def test_setting_off_shows_originals_and_default_is_on(jp):
    c, _ = jp
    assert "Rick Owens Men's Sweatshirt M" in shown(c.get("/").get_data(as_text=True))                      # ON by default
    st = c.get("/settings").get_data(as_text=True)
    assert 'name="auto_translate"' in st and "Auto-translate listings (EN)" in st and re.search(r'id="auto-translate"\s+checked', st)
    r = c.post("/settings", data={"display": "1", "view": "gallery", "img_size": "large", "auto_translate": ["0", "0"]})
    assert r.status_code == 302 and "ds_translate=0" in r.headers.get("Set-Cookie", "")
    h = c.get("/").get_data(as_text=True)
    assert shown(h) >= {"リック・オウエンス メンズ スウェット M", "스톤아일랜드 여성 자켓"} and 'class="pill tr"' not in h
    assert not re.search(r'id="auto-translate"\s+checked', c.get("/settings").get_data(as_text=True))
    assert 'data-tr="0"' in h
    j = c.get("/feed.json").get_json()
    assert j["auto_translate"] is False and "リック・オウエンス メンズ スウェット M" in {d["title"] for d in j["deals"]}
    c.post("/settings", data={"display": "1", "view": "gallery", "img_size": "large", "auto_translate": ["0", "1"]})
    assert "Rick Owens Men's Sweatshirt M" in shown(c.get("/").get_data(as_text=True))
    # ?tr= override beats the cookie; a display POST without the field leaves the choice alone
    assert "リック・オウエンス メンズ スウェット M" in shown(c.get("/?tr=0").get_data(as_text=True))
    r = c.post("/settings", data={"display": "1", "view": "table", "img_size": "xl"})
    assert "ds_translate" not in r.headers.get("Set-Cookie", "")


def test_feed_json_exposes_title_en_and_original(jp):
    c, _ = jp
    deals = {d["title_original"]: d for d in c.get("/feed.json").get_json()["deals"]}
    d = deals["リック・オウエンス メンズ スウェット M"]
    assert d["title"] == d["title_en"] == "Rick Owens Men's Sweatshirt M" and d["translated"] is True
    e = deals["Rick Owens Geobasket"]
    assert e["title"] == "Rick Owens Geobasket" and e["title_en"] == "" and e["translated"] is False
    assert {d["title"] for d in c.get("/feed.json?tr=0").get_json()["deals"]} >= {"リック・オウエンス メンズ スウェット M"}
    # platform filter (Rakuma / Bunjang / Yahoo JP ...)
    assert {d["platform"] for d in c.get("/feed.json?platform=Bunjang").get_json()["deals"]} == {"Bunjang"}
    assert [d["title"] for d in c.get("/feed.json?platform=Yahoo+JP").get_json()["deals"]] == ["Rick Owens Men's Sweatshirt M"]


def test_keyword_filter_matches_translated_and_original(jp):
    c, _ = jp
    def feed(q):
        return {d["title_original"] for d in c.get("/feed.json?" + q).get_json()["deals"]}
    assert feed("q=sweatshirt") == {"リック・オウエンス メンズ スウェット M"}        # English word finds a Japanese listing
    assert feed("q=jacket") == {"스톤아일랜드 여성 자켓"}                            # ...and a Korean one
    assert feed("q=スウェット") == {"リック・オウエンス メンズ スウェット M"}         # original text still matches
    assert feed("q=women's jacket stone") == {"스톤아일랜드 여성 자켓"}
    assert shown(c.get("/?q=sweatshirt").get_data(as_text=True)) == {"Rick Owens Men's Sweatshirt M"}
    assert shown(c.get("/watch/1?q=jacket").get_data(as_text=True)) == {"Stone Island Women's Jacket"}
    h = c.get("/?q=jacket").get_data(as_text=True)
    assert 'data-q="' in h or "Stone Island Women" in h


def test_gender_and_size_still_work_on_originals_and_title_en(jp):
    c, _ = jp
    assert infer({"title": "ストーンアイランド メンズ ジャケット"}) == "mens"
    assert infer({"title": "ステューシー ジャケット", "title_en": "Stussy Women's Jacket"}) == "womens"      # title_en as a second source
    assert facets.size_match({"title": "ステューシー ジャケット", "title_en": "Stussy Jacket Size M"}, "M") is True
    assert {d["title_original"] for d in c.get("/feed.json?gender=mens&size=M").get_json()["deals"]} == {"リック・オウエンス メンズ スウェット M"}


def infer(l):
    return facets.infer_gender(l)


def test_saved_page_and_zoom_carry_english_and_original(jp):
    c, _ = jp
    h = c.get("/saved").get_data(as_text=True)
    assert "window.DS.dt(l)" in h and "l.en" in h and "Original: " in h                                       # saved list prefers EN, keeps original
    home = c.get("/").get_data(as_text=True)
    m = re.findall(r'<span class="acts" data-l="([^"]*)"', home)
    datas = [json.loads(unescape(x)) for x in m]
    sw = next(d for d in datas if d["title"] == "リック・オウエンス メンズ スウェット M")
    assert sw["en"] == "Rick Owens Men's Sweatshirt M"
    eng = next(d for d in datas if d["title"] == "Rick Owens Geobasket")
    assert "en" not in eng
    b = c.get("/").get_data(as_text=True)
    assert "function dt(l)" in b and "data-tr=" in b and "EN · translated" in b                                 # zoom modal + saved toggle JS


# ---------------------------------------------------------------- image search (/search, /api/search)
def test_search_page_translates_live_results(search_app, remote):
    c = search_app
    h = c.post_search().get_data(as_text=True)
    t = shown(h)
    assert "Stone Island Men's Jacket" in t and "Stone Island Women's Jacket" in t and "ストーンアイランド メンズ ジャケット" not in t
    assert 'class="pill tr"' in h and "Original: ストーンアイランド メンズ ジャケット" in unescape(h)
    assert 'data-q="' in h and "men's jacket" in unescape(h).lower()                                          # client-side filter text includes EN
    assert len([x for x in remote.calls if x[0] in ("ja", "ko")]) == 2                                          # ONE ja + ONE ko request for the whole page
    off = c.post("/search?tr=0", data={"image_url": "https://img/q.jpg", "hint": "Stone Island jacket", "mode": "live"}).get_data(as_text=True)
    assert "ストーンアイランド メンズ ジャケット" in shown(off) and 'class="pill tr"' not in off


def test_api_search_has_title_en_and_original(search_app, remote):
    c = search_app
    j = c.post("/api/search", data={"image_url": "https://img/q.jpg", "hint": "Stone Island jacket", "live": "1"}).get_json()
    by = {r["title_original"]: r for r in j["results"]}
    r = by["ストーンアイランド メンズ ジャケット"]
    assert r["title"] == r["title_en"] == "Stone Island Men's Jacket" and r["translated"] is True
    assert by["Stone Island jacket"]["translated"] is False and j["auto_translate"] is True
    j = c.post("/api/search?tr=0", data={"image_url": "https://img/q.jpg", "hint": "Stone Island jacket", "live": "1"}).get_json()
    assert {r["title"] for r in j["results"]} >= {"ストーンアイランド メンズ ジャケット", "스톤아일랜드 여성 자켓"}
    assert all("title_en" in r and "title_original" in r for r in j["results"])


def test_live_keyword_filter_sees_english_titles(remote):
    """select_lane applies q BEFORE photos are fetched, so it translates the source's titles (one batch) first."""
    items = [{"id": "1", "title": "ストーンアイランド メンズ ジャケット", "image": "https://i/1", "platform": "Yahoo JP", "price": 100, "url": "https://e/1"},
             {"id": "2", "title": "ラモーンズ レザー コート", "image": "https://i/2", "platform": "Rakuma", "price": 100, "url": "https://e/2"},
             {"id": "3", "title": "Stone Island jacket", "image": "https://i/3", "platform": "Grailed", "price": 100, "url": "https://e/3"}]
    plan = {"keywords": "", "facets": facets.parse_args({"q": "jacket"})}
    lane = search.select_lane([dict(i) for i in items], plan, 10, set())
    assert {l["id"] for l in lane} == {"1", "3"}
    assert len(remote.calls) == 1
    plan2 = {"keywords": "", "facets": facets.parse_args({"q": "ramones"})}
    assert {l["id"] for l in search.select_lane([dict(i) for i in items], plan2, 10, set())} == {"2"}
    assert len(remote.calls) == 1                                                                              # cached
    nofilter = {"keywords": "", "facets": None}
    n = len(remote.calls)
    assert len(search.select_lane([dict(i) for i in items], nofilter, 10, set())) == 3 and len(remote.calls) == n


def test_indexed_candidates_expose_title_en(client):
    _, d = client
    import numpy as np
    from dealsniper import vision
    with d.conn() as cx:
        cx.execute("INSERT INTO images(url, phash, dhash, color, emb, fetched_at) VALUES(?,?,?,?,?,?)",
                   ("https://e.com/i7", "0" * 16, "0" * 16, "null", vision.to_bytes(np.ones(512, dtype=np.float32)), time.time()))
        cx.execute("UPDATE listings SET image=?, title_en=? WHERE id='fx7'", ("https://e.com/i7", "Rick Owens Men's Sweatshirt M"))
    rows = search.indexed_candidates()
    assert [r["title_en"] for r in rows] == ["Rick Owens Men's Sweatshirt M"]


def test_healthz_reports_translation_progress(jp, monkeypatch):
    c, d = jp
    assert c.get("/healthz").get_json() == {"ok": True}
    import app as appmod
    monkeypatch.setattr(appmod, "ADMIN_PW", "s3cret")
    with c.session_transaction() as s:
        s["admin"] = True
    j = c.get("/healthz").get_json()
    assert j["ok"] and j["translate"]["translated"] == 2 and "pending" in j["translate"] and "cached" in j["translate"]
