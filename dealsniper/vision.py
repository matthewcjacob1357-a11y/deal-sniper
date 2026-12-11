"""Image features for search, reference matching and fake-spotting. CPU-only, free:

* CLIP ViT-B/32 vision encoder, int8 ONNX (~89 MB file, ~200 MB RAM), lazy-loaded, 1 thread.
* pHash (DCT) and dHash, 64-bit hex - exact/near-duplicate photo detection.
* HSV colour histogram (8x3x3) - colourway similarity.
* Studio score - share of the border that is flat white/light-grey (stock/product shots).
* QC-mat score - share of the border that is saturated green or flat mid-grey with a
  square, top-down frame (replica-agent warehouse "QC photo" telltale).
Every function degrades gracefully: without the model, search uses hash + colour only."""
import io, json, os, threading
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

# Decompression-bomb guard: refuse absurd canvases before any pixels are decoded.
MAX_PIXELS = int(os.environ.get("DS_MAX_IMAGE_PIXELS", "40000000"))      # 40 MP (JPEG decodes downscaled)
MAX_FULL_DECODE_PIXELS = int(os.environ.get("DS_MAX_FULL_DECODE_PIXELS", "16000000"))  # PNG/WebP/GIF: 16 MP
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
SIDE = 448   # longest side we ever keep in memory


class ImageError(ValueError):
    """Unreadable / unsupported / too-large image. Message is safe to show."""

MODEL = os.environ.get("CLIP_MODEL", os.path.join(os.path.dirname(os.path.dirname(__file__)), "models",
                                                  "vision_model_quantized.onnx"))
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
MAX_BYTES = 6_000_000
_lock = threading.Lock()
_sess = None


SOFT_LIMIT_MB = int(os.environ.get("DS_SOFT_RSS_MB", "380"))   # Render free = 512 MB hard (container incl. cache)


def rss_mb():
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return None


def memory_tight():
    r = rss_mb()
    return r is not None and r >= SOFT_LIMIT_MB


def clip_available():
    return os.environ.get("DS_DISABLE_CLIP") != "1" and os.path.exists(MODEL)


def _load():
    global _sess
    if _sess is None:
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        so.enable_cpu_mem_arena = False
        # Pre-packing keeps a second, re-laid-out copy of every int8 weight matrix (~60 MB more
        # resident, more on some CPUs, plus a transient spike while packing). ~15% slower without it.
        so.add_session_config_entry("session.disable_prepacking", "1")
        _sess = ort.InferenceSession(MODEL, so, providers=["CPUExecutionProvider"])
    return _sess


def open_image(data):
    """Decode to an RGB image whose longest side is <= SIDE, without ever holding a full-size
    decode of a big photo: JPEGs are DCT-downscaled while decoding (draft), other formats are
    size-checked from the header first. Raises ImageError with a friendly message."""
    if isinstance(data, Image.Image):
        img = data
    else:
        if not data:
            raise ImageError("That file is empty.")
        if len(data) > MAX_BYTES:
            raise ImageError("That image is over 6 MB; please use a smaller photo.")
        head = bytes(data[:32])
        if head[4:12] in (b"ftypheic", b"ftypheix", b"ftyphevc", b"ftypmif1", b"ftypmsf1", b"ftypheim", b"ftypheis"):
            raise ImageError("HEIC photos aren't supported yet. On iPhone, share/export the photo as JPEG "
                             "(or set Camera > Formats > Most Compatible) and try again.")
        try:
            img = Image.open(io.BytesIO(data))
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as e:
            raise ImageError("Couldn't read that image (use a JPEG, PNG or WebP under 6 MB).") from e
        try:
            w, h = img.size
            if w * h > MAX_PIXELS:
                raise ImageError("That image's dimensions are too large; please use a smaller photo.")
            if img.format == "JPEG":
                img.draft("RGB", (SIDE, SIDE))  # fast DCT downscale while decoding (1/2 .. 1/8)
            elif w * h > MAX_FULL_DECODE_PIXELS:
                raise ImageError("That image's dimensions are too large; please use a JPEG or a smaller photo.")
            if getattr(img, "is_animated", False):
                img.seek(0)
            img.load()
        except ImageError:
            img.close()
            raise
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as e:
            img.close()
            raise ImageError("Couldn't read that image (it may be corrupt or truncated).") from e
    src = img
    try:
        if src.width > SIDE or src.height > SIDE:
            small = src.copy()
            small.thumbnail((SIDE, SIDE))   # shrink first so later copies are tiny
        else:
            small = src.copy()
    finally:
        if src is not data:
            src.close()
    out = ImageOps.exif_transpose(small)
    if out.mode != "RGB":
        if out.mode in ("RGBA", "LA", "PA") or (out.mode == "P" and "transparency" in out.info):
            bg = Image.new("RGB", out.size, (255, 255, 255))
            rgba = out.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            out = bg
        else:
            out = out.convert("RGB")
    out.thumbnail((SIDE, SIDE))
    return out


def _clip_prep(img):
    w, h = img.size
    s = 224 / min(w, h)
    img = img.resize((max(224, round(w * s)), max(224, round(h * s))), Image.BICUBIC)
    w, h = img.size
    l, t = (w - 224) // 2, (h - 224) // 2
    a = (np.asarray(img.crop((l, t, l + 224, t + 224)), dtype=np.float32) / 255.0 - MEAN) / STD
    return a.transpose(2, 0, 1)


def embed(img):
    if not clip_available():
        return None
    arr = _clip_prep(img)[None].astype(np.float32)
    with _lock:
        out = _load().run(None, {"pixel_values": arr})[0][0]
    return (out / (np.linalg.norm(out) + 1e-8)).astype(np.float32)


# ---------------------------------------------------------------- hashes
_DCT = None


def _dct_matrix(n=32):
    k = np.arange(n)
    m = np.cos(np.pi * (2 * k[None, :] + 1) * k[:, None] / (2 * n)) * np.sqrt(2 / n)
    m[0] /= np.sqrt(2)
    return m


def phash(img):
    global _DCT
    if _DCT is None:
        _DCT = _dct_matrix(32)
    g = np.asarray(img.convert("L").resize((32, 32), Image.LANCZOS), dtype=np.float32)
    d = (_DCT @ g @ _DCT.T)[:8, :8].flatten()
    bits = d > np.median(d[1:])
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def dhash(img):
    g = np.asarray(img.convert("L").resize((9, 8), Image.LANCZOS), dtype=np.int16)
    bits = (g[:, 1:] > g[:, :-1]).flatten()
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def hamming(a, b):
    if not a or not b:
        return 64
    return bin(int(a, 16) ^ int(b, 16)).count("1")


# ---------------------------------------------------------------- colour + frame heuristics
def color_hist(img):
    hsv = np.asarray(img.resize((64, 64)).convert("HSV"), dtype=np.float32) / 255.0
    h, s, v = hsv[..., 0].ravel(), hsv[..., 1].ravel(), hsv[..., 2].ravel()
    # ignore near-white/near-grey background pixels so the product's colour dominates
    fg = ~((s < 0.12) & (v > 0.85))
    if fg.sum() < 50:
        fg = np.ones_like(fg)
    hist, _ = np.histogramdd(np.stack([h[fg], s[fg], v[fg]], 1), bins=(8, 3, 3), range=((0, 1), (0, 1), (0, 1)))
    hist = hist.ravel()
    return (hist / (hist.sum() + 1e-8)).round(4).tolist()


def color_sim(a, b):
    if not a or not b:
        return None
    return float(np.minimum(np.asarray(a), np.asarray(b)).sum())


def _border(img, frac=0.08):
    a = np.asarray(img.resize((128, 128)), dtype=np.float32) / 255.0
    k = max(2, int(128 * frac))
    return np.concatenate([a[:k].reshape(-1, 3), a[-k:].reshape(-1, 3), a[:, :k].reshape(-1, 3),
                           a[:, -k:].reshape(-1, 3)])


def studio_score(img):
    """0-1: how much of the border is flat white / very light grey (studio or stock photo)."""
    b = _border(img)
    mx, mn = b.max(1), b.min(1)
    flat_light = (mn > 0.88) & (mx - mn < 0.06)
    return round(float(flat_light.mean()), 3)


def qc_score(img):
    """0-1: replica-agent QC photo telltale - border dominated by a saturated green
    cutting mat (or flat mid-grey warehouse table), boosted for square top-down frames."""
    b = _border(img, 0.12)
    r, g, bl = b[:, 0], b[:, 1], b[:, 2]
    green = (g > r + 0.08) & (g > bl + 0.02) & (g > 0.25) & (g < 0.85)
    # A cutting mat is flat; grass/turf (common, and innocent) is highly textured.
    lum = b @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    flat = float(lum[green].std()) < 0.06 if green.sum() > 20 else False
    mx, mn = b.max(1), b.min(1)
    grey_table = (mx - mn < 0.05) & (mn > 0.35) & (mn < 0.7)
    s = max(float(green.mean()) if flat else 0.0, 0.4 * float(grey_table.mean()))
    w, h = img.size
    if abs(w / h - 1) < 0.03:
        s *= 1.15
    return round(min(1.0, s), 3)


def features(data, want_clip=True):
    img = open_image(data)
    w, h = img.size
    emb = embed(img) if want_clip else None
    thumb = img.copy()
    thumb.thumbnail((160, 160))
    buf = io.BytesIO()
    thumb.save(buf, "JPEG", quality=70)
    return {"phash": phash(img), "dhash": dhash(img), "color": color_hist(img), "studio": studio_score(img),
            "qc": qc_score(img), "aspect": round(w / h, 3), "emb": emb, "thumb": buf.getvalue()}


def cos(a, b):
    if a is None or b is None:
        return None
    return float(np.dot(a, b))


def to_bytes(v):
    return None if v is None else np.asarray(v, dtype=np.float32).tobytes()


def from_bytes(b):
    return np.frombuffer(b, dtype=np.float32) if b else None


def similarity(q, t):
    """Blend for visual search. q/t: feature dicts (emb may be None). Returns (score 0-1, parts)."""
    parts = {}
    c = cos(q.get("emb"), t.get("emb"))
    if c is not None:
        parts["clip"] = round(c, 3)
    cs = color_sim(q.get("color"), t.get("color"))
    if cs is not None:
        parts["color"] = round(cs, 3)
    hd = min(hamming(q.get("phash"), t.get("phash")), hamming(q.get("dhash"), t.get("dhash")))
    parts["hash"] = round(max(0.0, 1 - hd / 32), 3)
    if "clip" in parts:
        # CLIP image-image cosine lives in ~[0.5, 1]; rescale so 0.5 -> 0, 1 -> 1
        clip01 = max(0.0, (parts["clip"] - 0.5) / 0.5)
        score = 0.7 * clip01 + 0.15 * parts.get("color", 0) + 0.15 * parts["hash"]
    else:
        score = 0.6 * parts.get("color", 0) + 0.4 * parts["hash"]
    return round(score, 4), parts
