import io, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import numpy as np
import pytest
from PIL import Image, ImageDraw

from dealsniper import authenticity as A, filters, scan, search, vision


@pytest.fixture(autouse=True)
def tmpdb(tmp_path, monkeypatch):
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    db.init()
    yield db


def jpeg(img):
    b = io.BytesIO()
    img.save(b, "JPEG", quality=90)
    return b.getvalue()


def sneaker(bg=(255, 255, 255), body=(30, 30, 30), sole=(240, 240, 230), w=400, h=300):
    im = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(im)
    d.polygon([(60, 200), (110, 110), (250, 95), (340, 170), (345, 200)], fill=body)
    d.rectangle([55, 200, 350, 225], fill=sole)
    d.line([(140, 120), (200, 160)], fill=sole, width=6)
    return im


def jacket(bg=(255, 255, 255), color=(200, 40, 40)):
    im = Image.new("RGB", (300, 400), bg)
    d = ImageDraw.Draw(im)
    d.polygon([(90, 60), (210, 60), (260, 160), (230, 170), (225, 350), (75, 350), (70, 170), (40, 160)], fill=color)
    return im


def qc_photo(item):
    im = Image.new("RGB", (500, 500), (40, 120, 70))
    d = ImageDraw.Draw(im)
    for x in range(0, 500, 50):
        d.line([(x, 0), (x, 500)], fill=(45, 128, 76), width=1)
    im.paste(item.resize((300, 225)), (100, 140))
    return im


def L(id, title, price, platform="Grailed", seller=None, cond="Used", feat=None, image=None):
    return {"platform": platform, "id": id, "title": title, "price": price, "shipping": 0, "currency": "USD",
            "condition": cond, "url": f"https://x/{id}", "image": image or "", "seller": seller or f"s_{id}",
            "location": "", "listed_at": "", "extra": "", "feat": feat, "text_reason": ""}


# ------------------------------------------------------------------ vision
def test_hashes_detect_reuse_and_differences():
    a = vision.open_image(jpeg(sneaker()))
    a2 = vision.open_image(jpeg(sneaker().resize((380, 285))))      # re-saved, resized copy
    b = vision.open_image(jpeg(jacket()))
    assert vision.hamming(vision.phash(a), vision.phash(a2)) <= 6
    assert vision.hamming(vision.dhash(a), vision.dhash(a2)) <= 6
    assert vision.hamming(vision.phash(a), vision.phash(b)) > 12


def test_color_hist_separates_colourways():
    red, red2, blue = (vision.color_hist(vision.open_image(jpeg(jacket(color=c))))
                       for c in [(200, 40, 40), (190, 45, 45), (40, 60, 200)])
    assert vision.color_sim(red, red2) > 0.7 > vision.color_sim(red, blue)


def test_studio_and_qc_scores():
    studio = vision.open_image(jpeg(sneaker()))
    qc = vision.open_image(jpeg(qc_photo(sneaker())))
    turf = Image.fromarray((np.random.RandomState(0).rand(50, 50, 3) * [60, 160, 60] + [20, 60, 20])
                           .astype("uint8")).resize((400, 400), Image.NEAREST)   # clumpy grass texture
    assert vision.studio_score(studio) > 0.8 and vision.qc_score(studio) < 0.2
    assert vision.qc_score(qc) > 0.7 and vision.studio_score(qc) < 0.1
    assert vision.qc_score(turf) < 0.2          # grass/turf is textured, not a cutting mat


@pytest.mark.skipif(not vision.clip_available(), reason="CLIP model not downloaded")
def test_clip_embeddings_rank_same_item_first():
    q = vision.features(jpeg(sneaker(bg=(245, 245, 245))))
    same = vision.features(jpeg(sneaker(bg=(255, 255, 255)).rotate(3, fillcolor=(255, 255, 255))))
    other = vision.features(jpeg(jacket()))
    assert q["emb"].shape == (512,) and abs(np.linalg.norm(q["emb"]) - 1) < 1e-3
    assert vision.cos(q["emb"], same["emb"]) > vision.cos(q["emb"], other["emb"])
    assert vision.similarity(q, same)[0] > vision.similarity(q, other)[0]


def test_similarity_falls_back_without_clip(monkeypatch):
    monkeypatch.setenv("DS_DISABLE_CLIP", "1")
    q = vision.features(jpeg(sneaker()))
    same = vision.features(jpeg(sneaker().resize((420, 315))))
    other = vision.features(jpeg(jacket(color=(40, 60, 200))))
    assert q["emb"] is None
    s1, p1 = vision.similarity(q, same)
    s2, _ = vision.similarity(q, other)
    assert "clip" not in p1 and s1 > s2


def test_search_rank_and_index(tmpdb):
    feats = {n: vision.features(jpeg(img)) for n, img in
             [("snk", sneaker()), ("jkt", jacket()), ("snk2", sneaker(body=(35, 35, 35)))]}
    q = feats["snk"]
    cands = [{"id": n, "title": n, **f} for n, f in feats.items() if n != "snk"]
    ranked = search.rank(q, cands)
    assert ranked[0]["id"] == "snk2"


# ------------------------------------------------------------------ engine signals
def F(img):
    return vision.features(jpeg(img), want_clip=False)


def test_s1_photo_reused_by_other_sellers_quarantined():
    f = F(sneaker())
    batch = [L("a", "Rick Owens Geobasket black 43", 300, seller="u1", feat=f),
             L("b", "Geobasket black milk 42", 310, seller="u2", feat=f),
             L("c", "Rick Owens geobasket", 305, seller="u3", feat=f, platform="Poshmark"),
             L("d", "Rick Owens Geobasket worn", 520, seller="u4", feat=F(jacket()))]
    r = A.assess(batch, {"retail": 1300})
    assert r["a"]["verdict"] == A.QUARANTINE and any("reused by 2" in x["label"] for x in r["a"]["reasons"])
    assert r["d"]["verdict"] == A.VERIFIED


def test_s1_single_cross_post_is_not_penalised():
    f = F(sneaker())
    batch = [L("a", "Rick Owens Geobasket 43", 500, seller="me", feat=f, platform="Grailed"),
             L("b", "Rick Owens Geobasket 43", 510, seller="me_posh", feat=f, platform="Poshmark")]
    r = A.assess(batch, {})
    assert r["a"]["verdict"] == A.VERIFIED
    assert any(x["label"] == "Cross-posted photo" for x in r["a"]["reasons"])


def test_s1_history_graph_across_watches():
    f = F(sneaker())
    hist = [{"phash": f["phash"], "platform": "Poshmark", "seller": f"x{i}", "listing_id": f"h{i}", "price": 200}
            for i in range(2)]
    r = A.assess([L("a", "Rick Owens Geobasket", 250, seller="u1", feat=f)], {}, history=hist)
    assert r["a"]["verdict"] == A.QUARANTINE


def test_s1_studio_photo_cheap_peer_listing():
    r = A.assess([L("a", "Margiela GAT 42 used", 120, feat=F(sneaker()))], {"retail": 595})
    assert any(x["label"].startswith("Stock/studio") for x in r["a"]["reasons"])
    r2 = A.assess([L("a", "Margiela GAT 42 used", 400, feat=F(sneaker()))], {"retail": 595})
    assert not any(x["impact"] < 0 for x in r2["a"]["reasons"])


def test_s2_qc_photo_and_agent_cues():
    r = A.assess([L("a", "Margiela GAT", 300, feat=F(qc_photo(sneaker())))], {})
    assert any(x["label"] == "Agent QC-style photo" for x in r["a"]["reasons"]) and r["a"]["score"] <= 55
    r = A.assess([L("a", "Margiela GAT weidian link in bio", 300)], {})
    assert r["a"]["verdict"] == A.QUARANTINE


def test_s3_new_at_fraction_of_retail_and_lower_tail_cluster():
    comps = [600, 620, 650, 700, 640, 610, 680, 660]
    batch = [L(f"n{i}", f"Arcteryx Alpha SV jacket {c}", 250 + i * 5, cond="New with tags", seller=f"z{i}")
             for i, c in enumerate(["red", "blue", "black"])]
    batch.append(L("w", "Arcteryx Alpha SV jacket worn", 220, cond="Flawed"))
    r = A.assess(batch, {"retail": 900}, comp_prices=comps)
    assert all(r[f"n{i}"]["verdict"] == A.QUARANTINE for i in range(3))
    assert any("Bunched" in x["label"] for x in r["n0"]["reasons"])
    # a genuinely worn, cheap one is a possible thrift steal, not a fake
    assert r["w"]["verdict"] in (A.VERIFIED, A.REVIEW)
    assert any("thrift" in x["label"] for x in r["w"]["reasons"])


def test_s4_seller_bulk_and_template_ring():
    bulk = [L(f"b{i}", f"Arcteryx Alpha SV Gore-Tex Pro Jacket {c}", 450, seller="speedysells", cond="New with tags")
            for i, c in enumerate(["Red", "Blue", "Black"])]
    ring = [L(f"r{i}", t, 470, seller=f"u{i}", cond="Gently used") for i, t in enumerate([
        "Arc'teryx Alpha SV Jacket, two-tone, GORE-TEX hardshell, size L.",
        "Arcteryx Alpha SV Jacket two tone GORE-TEX hardshell size L",
        "Arc'teryx Alpha SV Jacket, two-tone, GORE-TEX hardshell size L!"])]
    gen = [L("g", "Arc'teryx Light\u2011Ice\u2011White Alpha SV Gore\u2011Tex Pro Hard Shell Jacket", 480)]
    r = A.assess(bulk + ring + gen, {"retail": 900})
    assert any("3 cheap 'new' copies" in x["label"] for x in r["b0"]["reasons"])
    # a boutique listing three full-price new pairs is not penalised
    shop = [L(f"p{i}", f"Maison Margiela GAT Low {c}", 800, seller="boutique", cond="New with tags")
            for i, c in enumerate(["Red", "Blue", "Brown"])]
    r2 = A.assess(shop, {"retail": 595})
    assert r2["p0"]["verdict"] == A.VERIFIED
    assert any("Templated title" in x["label"] for x in r["r0"]["reasons"])
    assert any("Machine-generated" in x["label"] for x in r["g"]["reasons"])


def test_s5_reference_gate():
    ref = {"emb": np.array([1, 0, 0], dtype=np.float32), "color": [1.0]}
    good = L("g", "Rick Owens Geobasket", 500, feat={"emb": np.array([0.95, 0.31, 0], dtype=np.float32),
                                                     "color": [1.0], "phash": "0" * 16, "dhash": "0" * 16})
    bad = L("b", "Rick Owens Geobasket laces keychain", 60, feat={"emb": np.array([0.4, 0.92, 0], dtype=np.float32),
                                                                  "color": [1.0], "phash": "f" * 16, "dhash": "f" * 16})
    r = A.assess([good, bad], {}, refs=[ref])
    assert r["b"]["verdict"] == A.NOISE and r["b"]["ref_sim"] < 0.7
    assert r["g"]["verdict"] == A.VERIFIED and any("Strong visual match" in x["label"] for x in r["g"]["reasons"])


def test_lookalike_and_japanese_accessory_filtered():
    w = {"must_include": "geobasket|ジオバスケット"}
    assert filters.classify({"title": "リックオウエンス ジオバスケット風 ハイカットスニーカー", "price": 70}, w)[1].startswith("lookalike")
    assert filters.classify({"title": "Rick Owens ジオバスケット似 スニーカー", "price": 50}, w)[1].startswith("lookalike")
    assert "accessory" in filters.classify({"title": "ジオバスケット等に 適合 互換性のある シューレース", "price": 11}, w)[1]
    assert filters.classify({"title": "リックオウエンス ジオバスケット 中古 41", "price": 400}, w)[0]


def test_text_noise_and_rep_words_map_to_verdicts():
    a = L("a", "Margiela GAT box only", 40); a["text_reason"] = "accessory / packaging only"
    b = L("b", "Margiela GAT 1:1", 120); b["text_reason"] = "replica/fake wording"
    r = A.assess([a, b], {})
    assert r["a"]["verdict"] == A.NOISE and r["b"]["verdict"] == A.QUARANTINE


# ------------------------------------------------------------------ quarantine never poisons comps
def test_quarantined_listings_excluded_from_comps(tmpdb, monkeypatch):
    wid = tmpdb.save_watch({"name": "Alpha", "must_include": "alpha sv", "exclude": "", "sources": {},
                            "resell_platform": "grailed", "retail": 900, "ship_out": 15})
    clean = [L(f"c{i}", f"Arcteryx Alpha SV jacket used {i}", 480 + i * 10, cond="Gently used") for i in range(8)]
    fakes = [L(f"f{i}", f"Arcteryx Alpha SV Gore-Tex Pro Jacket {c} new", 250, seller="speedysells",
               cond="New with tags") for i, c in enumerate(["Red", "Blue", "Black", "Grey"])]
    r = scan.run_watch(tmpdb.get_watch(wid), listings=clean + fakes, analyse_images=False)
    assert r["verdicts"].get(A.QUARANTINE) == 4
    with tmpdb.conn() as c:
        prices = tmpdb.comp_prices(c, wid)
        tab = c.execute("SELECT COUNT(*) AS n FROM listings WHERE watch_id=? AND verdict=?", (wid, A.QUARANTINE)).fetchone()
    assert 250 not in prices and len(prices) == 8 and tab["n"] == 4
    assert r["baseline"]["ask_median"] >= 480


def test_rate_limit(tmpdb):
    assert all(tmpdb.rate_ok("ip", "scan", 3, 3600) for _ in range(3))
    assert not tmpdb.rate_ok("ip", "scan", 3, 3600)
    assert tmpdb.rate_ok("other", "scan", 3, 3600)


def test_public_flask_search_and_refs(tmpdb, monkeypatch):
    import app as appmod
    c = appmod.app.test_client()
    img = jpeg(sneaker())
    r = c.post("/search", data={"photo": (io.BytesIO(img), "q.jpg")}, content_type="multipart/form-data")
    assert r.status_code == 200 and b"Matching mode" in r.data
    with appmod.app.test_request_context("/", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        owner = appmod.ip_hash()
    wid = tmpdb.save_watch({"name": "GAT", "sources": {}, "resell_platform": "grailed", "created_by": owner})
    r = c.post(f"/watch/{wid}/refs", data={"photo": (io.BytesIO(img), "r.jpg")}, content_type="multipart/form-data")
    assert r.status_code == 302
    with tmpdb.conn() as cc:
        rid = cc.execute("SELECT id FROM refs WHERE watch_id=?", (wid,)).fetchone()["id"]
    assert c.get(f"/ref/{rid}.jpg").status_code == 200
    assert c.post(f"/watch/{wid}/delete").status_code in (302, 403)   # admin only
    r = c.post("/search", data={"image_url": "http://127.0.0.1/x.jpg"})
    assert b"private or internal" in r.data or b"couldn" in r.data.lower()


def test_s5_gate_is_batch_calibrated():
    """Studio reference vs real-world photos: genuine items sit around 0.55-0.80 and must survive;
    only clear outliers are filtered."""
    def item(i, c):
        e = np.array([c, (1 - c * c) ** 0.5, 0], dtype=np.float32)
        return L(f"x{i}", f"Arcteryx Alpha SV jacket {i}", 500 + i, feat={"emb": e, "color": [1.0],
                                                                         "phash": f"{i:016x}", "dhash": f"{i * 7919:016x}"})
    ref = {"emb": np.array([1, 0, 0], dtype=np.float32), "color": [1.0]}
    sims = [0.58, 0.66, 0.70, 0.72, 0.73, 0.75, 0.78, 0.45]
    r = A.assess([item(i, c) for i, c in enumerate(sims)], {}, refs=[ref])
    assert [r[f"x{i}"]["verdict"] == A.NOISE for i in range(len(sims))] == [False] * 7 + [True]


def test_review_ring_listings_never_become_comps(tmpdb):
    """'Gently used' copy-paste ring at Review must not set the market price."""
    wid = tmpdb.save_watch({"name": "Alpha", "must_include": "alpha sv", "sources": {}, "resell_platform": "grailed",
                            "retail": 900, "ship_out": 15})
    clean = [L(f"c{i}", f"Arcteryx Alpha SV {w} jacket", 480 + i * 15, cond="Gently used")
             for i, w in enumerate(["olive vintage", "red mens", "24k black", "orange large", "blue medium",
                                    "first edition", "dark jade", "green xl"])]
    ring = [L(f"r{i}", "Arc'teryx Alpha SV Jacket, two-tone, GORE-TEX hardshell, size L", 270 + i * 4,
              seller=f"ring{i}", cond="Gently used") for i in range(5)]
    r = scan.run_watch(tmpdb.get_watch(wid), listings=clean + ring, analyse_images=False)
    with tmpdb.conn() as c:
        prices = tmpdb.comp_prices(c, wid)
    assert len(prices) == 8 and min(prices) >= 480
    assert r["baseline"]["ask_median"] >= 480
    assert A.comp_eligible({"verdict": A.REVIEW, "reasons": [{"signal": "S5", "impact": -10}]})
    assert not A.comp_eligible({"verdict": A.REVIEW, "reasons": [{"signal": "S4", "impact": -30}]})
