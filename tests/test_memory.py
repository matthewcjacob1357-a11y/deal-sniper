"""Regression tests for the 2026-12-11 free-tier OOM crash loop after image search:
bounded image decoding, friendly errors for odd inputs, scan/search coordination, CLIP
session memory, bounded caches, and the /search route never 500ing."""
import io, json, os, subprocess, sys, textwrap, threading, time, zlib, gzip
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import numpy as np
import pytest
from PIL import Image

from dealsniper import fetch, images, memory, scan, search, vision

ROOT = os.path.dirname(os.path.dirname(__file__))


@pytest.fixture(autouse=True)
def tmpdb(tmp_path, monkeypatch):
    from dealsniper import db
    monkeypatch.setattr(db, "PATH", str(tmp_path / "t.db"))
    db._local.c = None
    db.init()
    memory._state.update(active=0, last_end=0.0)
    yield db
    db._local.c = None
    memory._state.update(active=0, last_end=0.0)


def jpeg(w, h, q=70, mode="RGB"):
    y, x = np.mgrid[0:h, 0:w]
    a = np.stack([(x * 255 // max(1, w - 1)), (y * 255 // max(1, h - 1)), ((x + y) % 256)], -1).astype(np.uint8)
    im = Image.fromarray(a, "RGB")
    if mode != "RGB":
        im = im.convert(mode)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=q)
    return b.getvalue()


def png(w, h, mode="RGB", color=(10, 200, 30)):
    b = io.BytesIO()
    Image.new(mode, (w, h), color if mode == "RGB" else color + (0,)).save(b, "PNG")
    return b.getvalue()


# ------------------------------------------------------------------ decoding
def test_big_phone_photo_is_downscaled_on_decode():
    data = jpeg(4032, 3024)   # 12 MP iPhone-size JPEG
    img = vision.open_image(data)
    assert img.mode == "RGB" and max(img.size) <= vision.SIDE


def test_big_photo_decode_peak_memory_is_small():
    """A 24 MP JPEG must decode without ever materialising the full-size bitmap (~72 MB)."""
    code = textwrap.dedent("""
        import io, sys, numpy as np
        sys.path.insert(0, %r)
        from PIL import Image
        from dealsniper import vision
        h, w = 4000, 6000
        y, x = np.mgrid[0:h, 0:w]
        noise = np.random.default_rng(0).integers(0, 40, (h // 8, w // 8, 3), dtype=np.uint8).repeat(8, 0).repeat(8, 1)
        a = (np.stack([x * 255 // w, y * 255 // h, np.mod(x // 7 + y // 5, 256)], -1).astype(np.uint8) + noise)
        del x, y, noise
        b = io.BytesIO(); Image.fromarray(a).save(b, "JPEG", quality=80); data = b.getvalue(); del a
        import gc, ctypes; gc.collect(); ctypes.CDLL("libc.so.6").malloc_trim(0)
        base = vision.rss_mb()
        try:
            open("/proc/self/clear_refs", "w").write("5")   # reset VmHWM to current RSS
        except OSError:
            pass
        for _ in range(5):
            img = vision.open_image(data); img.close()
        hwm = next(int(l.split()[1]) // 1024 for l in open("/proc/self/status") if l.startswith("VmHWM"))
        print(len(data), base, hwm, vision.rss_mb())
    """ % ROOT)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    size, base, peak, after = map(int, out.stdout.split())
    if size > vision.MAX_BYTES:
        pytest.skip("random JPEG larger than upload cap")
    # a full decode would be +72 MB (24 MP RGB); draft decode is ~1/8 x 1/8 of that
    assert peak - base < 25 and after - base < 25, (size, base, peak, after)


def test_oversized_dimensions_rejected_before_decode():
    b = io.BytesIO()
    Image.new("L", (7000, 7000)).save(b, "PNG")   # 49 MP, compresses to a few KB (decompression bomb)
    with pytest.raises(vision.ImageError, match="too large"):
        vision.open_image(b.getvalue())
    with pytest.raises(vision.ImageError, match="too large"):
        vision.open_image(png(4500, 4000))          # 18 MP PNG: no draft mode, refuse full decode


def test_heic_gets_clear_message():
    fake_heic = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + b"\x00" * 100
    with pytest.raises(vision.ImageError, match="HEIC"):
        vision.open_image(fake_heic)


@pytest.mark.parametrize("data", [b"", b"not an image at all", jpeg(800, 600)[:600]])
def test_corrupt_empty_truncated_raise_image_error(data):
    with pytest.raises(vision.ImageError):
        vision.open_image(data)


def test_too_many_bytes():
    with pytest.raises(vision.ImageError, match="6 MB"):
        vision.open_image(b"\xff\xd8\xff" + b"0" * (vision.MAX_BYTES + 1))


def test_rgba_cmyk_palette_gif_webp_all_become_rgb():
    rgba = png(300, 200, "RGBA", (255, 0, 0))
    img = vision.open_image(rgba)
    assert img.mode == "RGB" and img.getpixel((5, 5)) == (255, 255, 255)   # transparent -> white, not black
    assert vision.open_image(jpeg(640, 480, mode="CMYK")).mode == "RGB"
    for fmt in ("GIF", "WEBP"):
        b = io.BytesIO()
        Image.new("RGB", (900, 700), (0, 0, 255)).save(b, fmt)
        im = vision.open_image(b.getvalue())
        assert im.mode == "RGB" and max(im.size) <= vision.SIDE


def test_features_on_large_photo_without_clip(monkeypatch):
    monkeypatch.setenv("DS_DISABLE_CLIP", "1")
    f = vision.features(jpeg(4032, 3024))
    assert f["emb"] is None and len(f["phash"]) == 16 and f["thumb"][:2] == b"\xff\xd8"


def test_query_features_maps_errors_to_search_error():
    with pytest.raises(search.SearchError, match="HEIC"):
        search.query_features(upload=b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64)
    with pytest.raises(search.SearchError):
        search.query_features(upload=b"garbage")


# ------------------------------------------------------------------ CLIP session memory
@pytest.mark.skipif(not vision.clip_available(), reason="CLIP model not downloaded")
def test_clip_session_disables_prepacking_and_stays_small():
    code = textwrap.dedent("""
        import sys; sys.path.insert(0, %r)
        from dealsniper import vision
        from PIL import Image
        base = vision.rss_mb()
        e = vision.embed(Image.new("RGB", (448, 448), (200, 20, 20)))
        hwm = next(int(l.split()[1]) // 1024 for l in open("/proc/self/status") if l.startswith("VmHWM"))
        print(base, hwm, e.shape[0])
    """ % ROOT)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr
    base, hwm, dim = map(int, out.stdout.split())
    assert dim == 512
    assert hwm - base < 170, (base, hwm)   # was ~200+ MB with weight pre-packing


# ------------------------------------------------------------------ scan <-> search coordination
def test_memory_settling_and_cooldown(monkeypatch):
    assert not memory.settling()
    memory.search_started()
    assert memory.search_active() and memory.settling()
    memory.search_finished()
    assert not memory.search_active() and memory.settling()            # cooling down
    assert not memory.settling(now=time.time() + memory.COOLDOWN + 1)
    memory.search_finished()                                            # never goes negative
    assert memory._state["active"] == 0


def test_wait_until_settled_blocks_during_search():
    memory.search_started()
    calls = []

    def fake_sleep(s):
        calls.append(s)
        if len(calls) == 3:
            memory.search_finished()
            memory._state["last_end"] = 0.0
    memory.wait_until_settled(max_wait=60, poll=1, sleep=fake_sleep)
    assert len(calls) == 3


def L(i, image=True, reason=""):
    return {"id": f"x{i}", "title": f"item {i}", "price": 100, "image": f"https://img/{i}.jpg" if image else None,
            "text_reason": reason}


def test_scan_pauses_for_search_and_caps_new_photos(monkeypatch):
    monkeypatch.setattr(vision, "memory_tight", lambda: False)
    pauses, got = [], []
    feat = {"phash": "0" * 16, "dhash": "0" * 16, "color": None, "emb": None, "thumb": b""}
    n = scan.attach_features([L(i) for i in range(12)], budget=5, get=lambda u, want_clip: got.append(u) or feat,
                             pause=lambda: pauses.append(1))
    assert n == 5 and len(got) == 5 and len(pauses) == 5


def test_scan_defers_photos_when_memory_tight(monkeypatch):
    monkeypatch.setattr(vision, "memory_tight", lambda: True)
    monkeypatch.setattr(memory, "trim", lambda: 999)
    got = []
    ls = [L(i) for i in range(6)]
    n = scan.attach_features(ls, budget=40, get=lambda u, want_clip: got.append(u), pause=lambda: None)
    assert n == 0 and got == [] and all(l["feat"] is None for l in ls)


def test_live_search_releases_lock_and_flag_on_error(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("source exploded")
    monkeypatch.setattr(search, "_live_candidates", boom)
    with pytest.raises(RuntimeError):
        search.live_candidates({}, {"queries": {"grailed": {}}}, budget=1)
    assert not search.live_busy() and not memory.search_active()


def test_live_search_refuses_when_memory_stays_tight(monkeypatch):
    monkeypatch.setattr(vision, "memory_tight", lambda: True)
    monkeypatch.setattr(memory, "trim", lambda: 999)
    with pytest.raises(search.SearchError, match="busy"):
        search.live_candidates({}, {"queries": {"grailed": {}}}, budget=1)
    assert not search.live_busy() and not memory.search_active()


# ------------------------------------------------------------------ the /search route
def test_search_route_never_500s_on_unexpected_error(monkeypatch):
    import app as A
    def boom(**k):
        raise KeyError("weird listing field")
    monkeypatch.setattr(search, "resolve_query", boom)
    c = A.app.test_client()
    r = c.post("/search", data={"image_url": "https://img/q.jpg", "mode": "indexed"})
    assert r.status_code == 200 and "Something went wrong" in r.get_data(as_text=True)
    assert not memory.search_active()
    r = c.post("/api/search", json={"image_url": "https://img/q.jpg"})
    assert r.status_code == 500 and "error" in r.get_json()
    assert not memory.search_active()


def test_search_route_heic_upload_shows_message(monkeypatch):
    import app as A
    c = A.app.test_client()
    data = {"photo": (io.BytesIO(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64), "IMG_0001.HEIC"), "mode": "indexed"}
    r = c.post("/search", data=data, content_type="multipart/form-data")
    assert r.status_code == 200 and "HEIC" in r.get_data(as_text=True)


def test_back_to_back_searches_with_big_uploads(monkeypatch):
    """Repeated large uploads through the real route (CLIP off): every one 200, flag clear, RSS flat."""
    import app as A
    monkeypatch.setenv("DS_DISABLE_CLIP", "1")
    monkeypatch.setattr(A, "limited", lambda kind: False)
    c = A.app.test_client()
    big = jpeg(4032, 3024, q=85)
    rss = []
    for i in range(6):
        r = c.post("/search", data={"photo": (io.BytesIO(big), "big.jpg"), "mode": "indexed"},
                   content_type="multipart/form-data")
        assert r.status_code == 200 and "Something went wrong" not in r.get_data(as_text=True)
        rss.append(vision.rss_mb())
    assert not memory.search_active()
    assert rss[-1] - rss[1] < 20, rss


# ------------------------------------------------------------------ bounded caches
def test_fetch_page_cache_is_bounded(monkeypatch):
    fetch._cache.clear()
    monkeypatch.setattr(fetch, "CACHE_MAX_BYTES", 1_000_000)
    monkeypatch.setattr(fetch, "robots_ok", lambda u: True)
    class R:
        def __init__(self, b): self.b, self.headers, self.status = b, {}, 200
        def read(self, n=None): return self.b
        def getcode(self): return 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(fetch, "_open", lambda req, timeout=None: R(b"y" * 100_000))
    monkeypatch.setattr(fetch, "require_public_url", lambda u: None)
    for i in range(40):
        fetch.get(f"https://example.com/p{i}", gap=0)
    total = sum(len(v[1]) for v in fetch._cache.values())
    assert total <= 1_000_000 and len(fetch._cache) <= 120
    fetch._cache.clear()


def test_gunzip_is_capped():
    bomb = gzip.compress(b"\x00" * 5_000_000)
    assert len(fetch._gunzip(bomb, 6_000_000)) == 5_000_000
    with pytest.raises(ValueError):
        fetch._gunzip(bomb, 1_000_000)


def test_malloc_helpers_are_safe():
    memory.limit_arenas(2)
    assert memory.trim() is None or memory.trim() > 0
