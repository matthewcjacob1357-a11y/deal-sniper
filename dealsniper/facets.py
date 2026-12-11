"""Gender and size facets: inference, matching and filtering shared by every page.

* infer_gender(listing) -> "mens" | "womens" | "unisex" | "unknown"
* size_tokens(text) / size_match(listing, wanted) -> reliable size matching (letters, EU/US/IT/JP
  shoe + clothing sizes, waist sizes) that never reads a price or a year as a size.
* parse_args / apply: the `gender=`, `size=`, `strict=1`, `unk=1`, `q=`, `min_price=`, `max_price=` query parameters used by
  `/`, `/feed.json`, `/watch/<id>`, `/search` and `/api/search`."""
import re
from urllib.parse import urlparse

GENDERS = ("mens", "womens", "unisex")
GENDER_LABELS = {"": "All", "mens": "Men's", "womens": "Women's", "unisex": "Unisex"}

# ---------------------------------------------------------------- gender
_UNISEX = re.compile(
    r"unisex|gender[- ]?neutral|(?<![a-z])men'?s?\s*(?:/|&|and|\+)\s*wom[ae]n|"
    r"(?<![a-z])wom[ae]n(?:['’]?s)?\s*(?:/|&|and|\+)\s*men|ユニセックス|男女兼用|男女共用|남녀공용|유니섹스|ジェンダーレス")
_MEN = re.compile(
    r"(?<![a-z])(?:men(?:['’]?s)?(?:wear)?|male|homme|gentlemen)(?![a-z])|(?<![ィイウ])メンズ|紳士|男性|男の子|"
    r"남성|남자|맨즈|남성용", re.I)
_WOMEN = re.compile(
    r"(?<![a-z])(?:wom[ae]n(?:['’]?s)?(?:wear)?|wmns?|wmn|ladies|lady['’]?s|female|femme|donna)(?![a-z])|"
    r"レディース|ウィメンズ|ウイメンズ|婦人|女性|女の子|여성|여자|우먼|레이디스|여성용", re.I)
# garments that are (almost) only sold as women's; used only when nothing explicit is said
_WOMEN_ITEMS = re.compile(
    r"(?<![a-z])(?:dress(?:es)?(?! ?(?:shirt|shoes?|pants?|boots?|socks?|watch|slacks|trousers|belt|jacket|coat|loafers?|sneakers?))|"
    r"gowns?|skirts?|blouses?|bras?|bikinis?|lingerie|heels|pumps|stilettos|camisoles?|leggings|negligee)(?![a-z])|"
    r"ワンピース|スカート|ブラウス|원피스|스커트|치마", re.I)
_URL_MEN = re.compile(r"/(?:mens?|menswear|male)(?:[-_/]|$)", re.I)
_URL_WOMEN = re.compile(r"/(?:womens?|womenswear|ladies|female)(?:[-_/]|$)", re.I)


def _structured(v):
    """Platform-supplied department/category text -> gender (Grailed 'menswear', Poshmark 'Women', 2nd Street 'Men's ...')."""
    t = (v or "").strip().lower() if isinstance(v, str) else ""
    if not t:
        return None
    if t in GENDERS:
        return t
    if _UNISEX.search(t) or t in ("all", "any", "neutral"):
        return "unisex" if t not in ("all", "any") else None
    m, w = bool(_MEN.search(t)), bool(_WOMEN.search(t))
    if m and w:
        return "unisex"
    return "mens" if m else "womens" if w else None


def text_gender(text):
    """Explicit gender wording in text: 'mens' / 'womens' / 'unisex' / None."""
    t = text or ""
    if _UNISEX.search(t):
        return "unisex"
    m, w = bool(_MEN.search(t)), bool(_WOMEN.search(t))
    if m and w:
        return "unisex"
    return "mens" if m else "womens" if w else None


def infer_gender(l):
    """Best gender for a listing. Order: explicit wording in the title (any language) > the platform's own
    department/category field > URL path > women's-only garment words > platform default (Grailed is
    menswear-first) > 'unknown' (no signal at all)."""
    g = text_gender(l.get("title")) or text_gender(l.get("title_en"))
    if g:
        return g
    g = _structured(l.get("gender"))
    if g:
        return g
    path = urlparse(l.get("url") or "").path
    if _URL_WOMEN.search(path):
        return "womens"
    if _URL_MEN.search(path):
        return "mens"
    if _WOMEN_ITEMS.search(l.get("title") or "") or _WOMEN_ITEMS.search(l.get("title_en") or ""):
        return "womens"
    if (l.get("platform") or "").lower() == "grailed":
        return "mens"
    return "unknown"


def gender_ok(g, wanted, strict=False):
    """'' / 'all' -> everything. mens -> mens + unisex (+ unknown unless strict); womens likewise; unisex -> unisex only."""
    wanted = (wanted or "").lower()
    if wanted not in GENDERS:
        return True
    if wanted == "unisex":
        return g == "unisex"
    if g == wanted or g == "unisex":
        return True
    return g == "unknown" and not strict


# ---------------------------------------------------------------- sizes
_LETTERS = {"xxxs": "XXXS", "3xs": "XXXS", "xxs": "XXS", "2xs": "XXS", "xs": "XS", "s": "S", "m": "M", "l": "L", "xl": "XL",
            "xxl": "XXL", "2xl": "XXL", "xxxl": "3XL", "3xl": "3XL", "xxxxl": "4XL", "4xl": "4XL",
            "small": "S", "medium": "M", "large": "L", "x-small": "XS", "x-large": "XL", "xx-large": "XXL",
            "extra small": "XS", "extra large": "XL", "extra-small": "XS", "extra-large": "XL"}
_LETTER_RX = (r"xxxxl|xxxl|xxxs|xxl|xxs|[234]xl|[23]xs|xl|xs|x-small|x-large|xx-large|extra[ -]small|extra[ -]large|"
              r"small|medium|large|s|m|l")
_SYS = r"eu|it|fr|us|uk|jp|au|de|kr|w"
_ONE = re.compile(r"(?<![a-z0-9])(?:one[ -]?size|free[ -]?size|os|osfa|フリー(?:サイズ)?|ワンサイズ|프리(?:사이즈)?|free)(?![a-z0-9])", re.I)
_PRICEY = r"(?<![\d.$¥€£￥/#\-])"      # not preceded by a digit, decimal point, currency sign, '/', '#' or '-'
_NOT_UNIT = r"(?![\d])(?!\s*(?:/\d|%|mm\b|gb\b|oz\b|ml\b|inch|in\b|\"|yr|years?|k\b|円|ドル|usd|jpy|¥))"
_WAIST_INSEAM = re.compile(r"(?<![\d.])(\d{2})\s*[x×]\s*\d{2}(?![\d])", re.I)
_CM = re.compile(r"(?<![\d.])(\d{2}(?:\.\d)?)\s*cm\b", re.I)
_PREFIXED = re.compile(r"(?<![a-z])(" + _SYS + r")\s*[:.\-]?\s*(\d{1,2}(?:\.5)?)" + _NOT_UNIT, re.I)
_SUFFIXED = re.compile(_PRICEY + r"(\d{1,2}(?:\.5)?)\s*(eu|it|us|uk|jp|fr)(?![a-z])", re.I)
_SIZE_WORD = re.compile(r"(?<![a-z])(?:size|sz|sze|sizes|taille|サイズ|사이즈|tag(?:ged)?)\s*[:.\-]?\s*(\d{1,2}(?:\.5)?)" + _NOT_UNIT, re.I)
_SEASON = re.compile(r"(?:\b(?:ss|fw|aw|s/s|f/w|a/w|pre|cruise|resort|no\.?|vol\.?|ver\.?|v)\s*'?\s*$)", re.I)
_BARE = re.compile(_PRICEY + r"(?<![a-z])(\d{2}(?:\.5)?)" + _NOT_UNIT + r"(?![a-z])")


def _num(v):
    f = float(v)
    return str(int(f)) if f == int(f) else str(f)


def _letters(t, out):
    for m in re.finditer(r"(?<![a-z0-9])(" + _LETTER_RX + r")(?![a-z0-9])", t):
        out.add(("", _LETTERS.get(m.group(1).replace(" ", "-"), _LETTERS.get(m.group(1), m.group(1).upper()))))


def size_tokens(text, field=False):
    """Set of (system, value) tokens: ('', 'M'), ('eu', '42'), ('us', '9.5'), ('', '32') waist, ('cm', '27.5').
    field=True: `text` is a dedicated size field (any short number counts). field=False: `text` is a
    free-text title, so a number only counts when it is marked as a size ('size 42', 'EU 42', 'W32',
    '42 EU') or is a bare 2-digit size at a plausible spot; prices, years, season codes and
    measurements are ignored."""
    t = (text or "").lower().replace("＋", "+")
    out = set()
    if not t.strip():
        return out
    if _ONE.search(t):
        out.add(("", "OS"))
        t = _ONE.sub(" ", t)
    for m in _CM.finditer(t):
        out.add(("cm", _num(m.group(1))))
    t = _CM.sub(" ", t)
    for m in _WAIST_INSEAM.finditer(t):
        out.add(("", _num(m.group(1))))
        out.add(("w", _num(m.group(1))))
    t = _WAIST_INSEAM.sub(" ", t)
    for rx in (_PREFIXED,):
        for m in rx.finditer(t):
            if field or float(m.group(2)) >= 1:
                sys_, v = m.group(1).lower(), _num(m.group(2))
                out.add(("w", v) if sys_ == "w" else (sys_, v))
                if sys_ == "w":
                    out.add(("", v))
        t = rx.sub(" ", t)
    for m in _SUFFIXED.finditer(t):
        out.add((m.group(2).lower(), _num(m.group(1))))
    t = _SUFFIXED.sub(" ", t)
    for m in _SIZE_WORD.finditer(t):
        out.add(("", _num(m.group(1))))
    t = _SIZE_WORD.sub(" ", t)
    if field:
        for m in re.finditer(_PRICEY + r"(?<![a-z])(\d{1,2}(?:\.5)?)" + _NOT_UNIT + r"(?![a-z])", t):
            out.add(("", _num(m.group(1))))
        _letters(t, out)
    else:
        for m in _BARE.finditer(t):
            if _SEASON.search(t[:m.start()]) or not (28 <= float(m.group(1)) <= 52):
                continue
            out.add(("", _num(m.group(1))))
        # standalone letter size in a title only when it is a clear size token (not a stray 'm'/'l'/'s')
        for m in re.finditer(r"(?<![a-z0-9'])(xxxs|xxs|xs|xl|xxl|xxxl|[23]xl|small|medium|large)(?![a-z0-9])", t):
            out.add(("", _LETTERS[m.group(1)]))
        for m in re.finditer(r"(?:size|sz|taille|サイズ|사이즈)\s*[:.\-]?\s*(" + _LETTER_RX + r")(?![a-z0-9])", t):
            out.add(("", _LETTERS.get(m.group(1), m.group(1).upper())))
        for m in re.finditer(r"(?<![a-z0-9'\-])(s|m|l)(?:\s*$|\s*[\)\]/\-])", t):   # trailing 'M' as in "Jacket M"
            out.add(("", m.group(1).upper()))
    return out


def listing_sizes(l):
    """Tokens for a listing: the size field wins; the title is only a fallback."""
    return (size_tokens(l.get("size") or "", field=True) or size_tokens(l.get("title") or "")
            or (size_tokens(l["title_en"]) if l.get("title_en") and l["title_en"] != l.get("title") else set()))


def parse_wanted(wanted):
    """'42, US 9, M/L, one size' -> set of tokens (comma / semicolon / slash-between-letters separated)."""
    out = set()
    for piece in re.split(r"[,;、]+", wanted or ""):
        piece = piece.strip()
        if piece:
            out |= size_tokens(piece, field=True)
    return out


def tokens_match(have, want):
    for ws, wv in want:
        for hs, hv in have:
            if wv.lower() == hv.lower() and (ws == hs or not ws or not hs):
                return True
    return False


def size_match(listing, wanted):
    """True/False, or None when the listing shows no size at all. wanted: '42, 43, US 9, M'."""
    want = parse_wanted(wanted)
    if not want:
        return True
    have = listing_sizes(listing)
    if not have:
        return None
    return tokens_match(have, want)


def size_attr(l):
    """Canonical tokens for a data-size attribute ('m eu:42 32'), read back by the page's JS."""
    return " ".join(sorted((f"{s}:{v}" if s else v).lower() for s, v in listing_sizes(l)))


# ---------------------------------------------------------------- request params + filtering
MAX_Q = 80


def _price(v):
    """'100', '$1,250.50', 99.5 -> float >= 0; anything else (blank, text, negative, NaN, inf) -> None."""
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(str(v).strip().replace("$", "").replace(",", ""))
    except ValueError:
        return None
    return x if x == x and 0 <= x < 1e9 else None


def num(v):
    """Price for display / URLs: 100.0 -> '100', 99.5 -> '99.5'."""
    return "" if v is None else f"{v:g}"


def parse_args(args):
    """-> {'gender', 'size', 'strict', 'unk', 'q': str, 'min_price': float|None, 'max_price': float|None}.
    Unknown / invalid values are ignored (never an error); min > max is swapped."""
    g = str(args.get("gender") or "").strip().lower()
    g = {"men": "mens", "man": "mens", "male": "mens", "women": "womens", "woman": "womens", "female": "womens"}.get(g, g)
    flag = lambda k: str(args.get(k) or "").strip().lower() in ("1", "true", "yes", "on")
    lo, hi = _price(args.get("min_price")), _price(args.get("max_price"))
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    return {"gender": g if g in GENDERS else "", "size": re.sub(r"\s+", " ", str(args.get("size") or "").strip())[:80],
            "strict": flag("strict"), "unk": flag("unk"),
            "q": re.sub(r"\s+", " ", str(args.get("q") or "").strip())[:MAX_Q],
            "min_price": lo, "max_price": hi}


def active(f):
    return bool(f.get("gender") or f.get("size") or f.get("q") or f.get("min_price") is not None
                or f.get("max_price") is not None)


def haystack(l):
    """Lower-cased searchable text of a listing: original title, English title, brand, seller and marketplace."""
    return " ".join(str(l.get(k) or "") for k in ("title", "title_en", "brand", "seller", "platform")).lower()


def q_ok(text, q):
    """Every word of the quick search must appear (substring, case-insensitive) in `text` (already lower-cased)."""
    return all(t in text for t in (q or "").lower().split())


def price_ok(price, lo, hi):
    if lo is None and hi is None:
        return True
    try:
        p = float(price)
    except (TypeError, ValueError):
        return False
    return p == p and (lo is None or p >= lo) and (hi is None or p <= hi)


def row_ok(l, f):
    if f.get("q") and not q_ok(haystack(l), f["q"]):
        return False
    if not price_ok(l.get("price"), f.get("min_price"), f.get("max_price")):
        return False
    if f.get("gender") and not gender_ok(infer_gender(l), f["gender"], f.get("strict")):
        return False
    if f.get("size"):
        sm = size_match(l, f["size"])
        if sm is False or (sm is None and not f.get("unk")):
            return False
    return True


def annotate(rows):
    """Add the normalised `gender`, `size_attr` and lower-cased `q_attr` to each row (display, JSON and data-* attributes)."""
    for r in rows:
        r["gender"] = infer_gender(r)
        r["size_attr"] = size_attr(r)
        r["q_attr"] = haystack(r)
    return rows


def apply(rows, f):
    rows = annotate(list(rows))
    return [r for r in rows if row_ok(r, f)] if active(f) else rows


def carry(f):
    """Query params that keep the facets across links/forms."""
    p = []
    if f.get("gender"):
        p.append(("gender", f["gender"]))
    if f.get("size"):
        p.append(("size", f["size"]))
    if f.get("strict"):
        p.append(("strict", "1"))
    if f.get("unk"):
        p.append(("unk", "1"))
    if f.get("q"):
        p.append(("q", f["q"]))
    if f.get("min_price") is not None:
        p.append(("min_price", num(f["min_price"])))
    if f.get("max_price") is not None:
        p.append(("max_price", num(f["max_price"])))
    return p


def price_label(lo, hi):
    if lo is not None and hi is not None:
        return f"${lo:,.0f}–${hi:,.0f}"
    return f"≥ ${lo:,.0f}" if lo is not None else f"≤ ${hi:,.0f}"


SIZE_SUGGESTIONS = ["XS", "S", "M", "L", "XL", "XXL", "One size", "28", "30", "32", "34", "36", "38", "40", "42", "43", "44",
                    "46", "48", "50", "US 8", "US 9", "US 10", "US 11", "EU 41", "EU 42", "EU 43", "EU 44", "IT 48", "JP 2"]
