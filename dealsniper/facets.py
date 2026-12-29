"""Gender and size facets: inference, matching and filtering shared by every page.

* infer_gender(listing) -> "mens" | "womens" | "unisex" | "unknown"
* size_tokens(text) / size_match(listing, wanted) -> reliable size matching (letters, EU/US/IT/JP
  shoe + clothing sizes, waist sizes) that never reads a price or a year as a size.
* Shoe sizes convert across US men's / US women's / EU / UK / JP cm / KR mm (via foot length), and clothing numbers
  (IT 48, JP 2, KR 95, KR women's 66, 9号) convert to letter sizes, so 'US 9' finds 'EU 42', '27cm' and '270'.
* parse_args / apply: the `gender=`, `size=`, `strict=1`, `unk=1`, `q=`, `min_price=`, `max_price=`, `auction=1` query parameters used by
  `/`, `/feed.json`, `/watch/<id>`, `/search` and `/api/search`."""
import functools, re, time
from urllib.parse import urlparse

from . import filters, query, taxonomy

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
_PRICEY = r"(?<![\d.$¥€£￥₩/#\-])"      # not preceded by a digit, decimal point, currency sign, '/', '#' or '-'
_NOT_UNIT = r"(?![\d])(?!\s*(?:/\d|%|mm\b|㎜|gb\b|oz\b|ml\b|inch|in\b|\"|yr|years?|k\b|円|원|만|ドル|usd|jpy|krw|¥|,\d))"
_WAIST_INSEAM = re.compile(r"(?<![\d.])(\d{2})\s*[x×]\s*\d{2}(?![\d])", re.I)
_CM = re.compile(r"(?<![\d.])(\d{2}(?:\.\d)?)\s*(?:cm\b|㎝|センチ)", re.I)
# Korean shoe sizes are millimetres ('270', '270mm', 'KR 270', '사이즈 270'); 85-115 are Korean clothing sizes (95 = M)
_MM = re.compile(r"(?<![\d.,])(\d{3})\s*(?:mm\b|㎜|미리)", re.I)
_KR3 = re.compile(r"(?:(?<![a-z])kr|size|sz|サイズ|사이즈|호)\s*[:.\-]?\s*(\d{3})(?![\d,.])", re.I)
# gendered US shoe sizes: 'M9', 'W8', 'US W 8', "men's 9", "women's 8.5", 'wmns 7'
_GENDERED = re.compile(r"(?:(?<![a-z])us\s*(m|w)\s*[:.\-]?\s*|(?<![a-z])(m|w)(?=\d)|"
                       r"(?<![a-z])(men'?s|mens|wmns?|women'?s|womens)\s*(?:us\s*)?(?:size\s*)?[:.\-]?\s*)"
                       r"(\d{1,2}(?:\.5)?)" + _NOT_UNIT + r"(?![a-z])", re.I)
_GO = re.compile(r"(?<![\d.])(\d{1,2})\s*号")      # Japanese women's dress sizes (7号, 9号, 11号)
_PREFIXED = re.compile(r"(?<![a-z])(" + _SYS + r")\s*[:.\-]?\s*(\d{1,2}(?:\.5)?)" + _NOT_UNIT, re.I)
_SUFFIXED = re.compile(_PRICEY + r"(\d{1,2}(?:\.5)?)\s*(eu|it|us|uk|jp|fr)(?![a-z])", re.I)
_SIZE_WORD = re.compile(r"(?<![a-z])(?:size|sz|sze|sizes|taille|サイズ|사이즈|tag(?:ged)?)\s*[:.\-]?\s*(\d{1,2}(?:\.5)?)" + _NOT_UNIT, re.I)
_SEASON = re.compile(r"(?:\b(?:ss|fw|aw|s/s|f/w|a/w|pre|cruise|resort|no\.?|vol\.?|ver\.?|v)\s*'?\s*$)", re.I)
_BARE = re.compile(_PRICEY + r"(?<![a-z])(\d{2}(?:\.5)?)" + _NOT_UNIT + r"(?![a-z])")
_BARE3 = re.compile(_PRICEY + r"(?<![a-z])(\d{3})" + _NOT_UNIT + r"(?![a-z])")


def _num(v):
    f = float(v)
    return str(int(f)) if f == int(f) else str(f)


def _letters(t, out):
    for m in re.finditer(r"(?<![a-z0-9])(" + _LETTER_RX + r")(?![a-z0-9])", t):
        out.add(("", _LETTERS.get(m.group(1).replace(" ", "-"), _LETTERS.get(m.group(1), m.group(1).upper()))))


def _kr3(v, out):
    """3-digit Korean size: 200-330 mm shoes or 85-115 clothing (multiples of 5)."""
    n = int(v)
    if n % 5 == 0 and (200 <= n <= 330 or 85 <= n <= 115):
        out.add(("kr", str(n)))


def size_tokens(text, field=False, shoe=False):
    """Set of (system, value) tokens: ('', 'M'), ('eu', '42'), ('us', '9.5'), ('usw', '8'), ('', '32') waist,
    ('cm', '27.5'), ('kr', '270'). field=True: `text` is a dedicated size field (any short number counts).
    field=False: `text` is a free-text title, so a number only counts when it is marked as a size ('size 42',
    'EU 42', 'W32', '42 EU', '27cm', '270mm') or is a bare 2-digit size at a plausible spot; prices, years,
    season codes and measurements are ignored. shoe=True (the listing is footwear): a bare 3-digit Korean
    millimetre size in a title ('지오바스켓 270') counts too."""
    t = (text or "").lower().replace("＋", "+").replace("．", ".")
    out = set()
    if not t.strip():
        return out
    if _ONE.search(t):
        out.add(("", "OS"))
        t = _ONE.sub(" ", t)
    for m in _CM.finditer(t):
        out.add(("cm", _num(m.group(1))))
    t = _CM.sub(" ", t)
    for rx in (_MM, _KR3):
        for m in rx.finditer(t):
            _kr3(m.group(1), out)
        t = rx.sub(" ", t)
    for m in _GO.finditer(t):
        out.add(("jpw", m.group(1)))
    t = _GO.sub(" ", t)
    for m in _WAIST_INSEAM.finditer(t):
        out.add(("", _num(m.group(1))))
        out.add(("w", _num(m.group(1))))
    t = _WAIST_INSEAM.sub(" ", t)

    def gendered(m):
        g = (m.group(1) or m.group(2) or m.group(3) or "").lower()
        v = float(m.group(4))
        if not 3 <= v <= 17:
            return m.group(0)
        out.add(("usw" if g.startswith("w") else "us", _num(m.group(4))))
        return " "
    t = _GENDERED.sub(gendered, t)
    for m in _PREFIXED.finditer(t):
        if field or float(m.group(2)) >= 1:
            sys_, v = m.group(1).lower(), _num(m.group(2))
            if sys_ == "w" and float(v) < 20:          # 'W8' is a women's shoe size, 'W32' a waist
                out.add(("usw", v))
            elif sys_ == "w":
                out.add(("w", v))
                out.add(("", v))
            else:
                out.add((sys_, v))
    t = _PREFIXED.sub(" ", t)
    for m in _SUFFIXED.finditer(t):
        out.add((m.group(2).lower(), _num(m.group(1))))
    t = _SUFFIXED.sub(" ", t)
    for m in _SIZE_WORD.finditer(t):
        out.add(("", _num(m.group(1))))
    t = _SIZE_WORD.sub(" ", t)
    if field:
        for m in re.finditer(_PRICEY + r"(?<![a-z])(\d{1,2}(?:\.5)?)" + _NOT_UNIT + r"(?![a-z])", t):
            out.add(("", _num(m.group(1))))
        for m in _BARE3.finditer(t):
            _kr3(m.group(1), out)
        _letters(t, out)
    else:
        for m in _BARE.finditer(t):
            if _SEASON.search(t[:m.start()]) or not (28 <= float(m.group(1)) <= 52):
                continue
            out.add(("", _num(m.group(1))))
        if shoe:
            for m in _BARE3.finditer(t):
                if 220 <= int(m.group(1)) <= 310 and not _SEASON.search(t[:m.start()]):
                    _kr3(m.group(1), out)
        # standalone letter size in a title only when it is a clear size token (not a stray 'm'/'l'/'s')
        for m in re.finditer(r"(?<![a-z0-9'])(xxxs|xxs|xs|xl|xxl|xxxl|[23]xl|small|medium|large)(?![a-z0-9])", t):
            out.add(("", _LETTERS[m.group(1)]))
        for m in re.finditer(r"(?:size|sz|taille|サイズ|사이즈)\s*[:.\-]?\s*(" + _LETTER_RX + r")(?![a-z0-9])", t):
            out.add(("", _LETTERS.get(m.group(1), m.group(1).upper())))
        for m in re.finditer(r"(?<![a-z0-9'])(s|m|l)(?:\s*$|\s*[\)\]/\-])", t):   # trailing 'M' as in "Jacket M"
            out.add(("", m.group(1).upper()))
    return out


# ---------------------------------------------------------------- size conversion
# Every shoe size is turned into an approximate foot length in cm so sizes from different systems can be compared:
# cm = slope * value + offset, accepted only inside [lo, hi]. Anchors: US men's 9 = UK 8 = EU 42 = 27 cm = KR 270;
# US women's = US men's + 1.5. Brands disagree by about half a size, so two sizes from *different* systems match
# when they are within SHOE_TOL cm; two sizes in the *same* system must be equal (US 9 never matches US 9.5).
SHOE_SYSTEMS = {"us": (1.0, 18.0, 3, 16), "usw": (1.0, 16.5, 4, 17.5), "uk": (1.0, 19.0, 2, 15),
                "eu": (0.8, -6.6, 34, 50), "cm": (1.0, 0.0, 20, 33), "kr": (0.1, 0.0, 200, 330)}
SHOE_TOL = 0.45
SHOE_LABELS = (("us", "US"), ("usw", "US W"), ("eu", "EU"), ("uk", "UK"), ("cm", "JP"), ("kr", "KR"))

# Clothing: numeric systems -> letter size (tops / outerwear / knits; never bottoms or shoes).
MENS_LETTERS = {
    "it": {44: "XS", 46: "S", 48: "M", 50: "L", 52: "XL", 54: "XXL", 56: "3XL"},      # IT / EU / FR menswear
    "jp": {0: "XS", 1: "S", 2: "M", 3: "L", 4: "XL", 5: "XXL"},                       # JP 1-5 (Visvim, Kapital, Sacai...)
    "kr": {85: "XS", 90: "S", 95: "M", 100: "L", 105: "XL", 110: "XXL", 115: "3XL"},  # KR chest sizes
}
WOMENS_LETTERS = {
    "it": {38: "XS", 40: "S", 42: "M", 44: "L", 46: "XL", 48: "XXL"},
    "fr": {34: "XS", 36: "S", 38: "M", 40: "L", 42: "XL", 44: "XXL"},
    "us": {0: "XS", 2: "XS", 4: "S", 6: "S", 8: "M", 10: "M", 12: "L", 14: "L", 16: "XL"},
    "jp": {0: "XS", 1: "S", 2: "M", 3: "L", 4: "XL", 5: "XXL"},
    "jpw": {5: "XS", 7: "S", 9: "M", 11: "L", 13: "XL", 15: "XXL"},                   # 7号 / 9号 / 11号
    "kr": {44: "XS", 55: "S", 66: "M", 77: "L", 88: "XL", 85: "XS", 90: "S", 95: "M", 100: "L", 105: "XL"},
}
_SYS_ALIAS = {"eu": "it", "de": "it"}           # clothing: EU / DE numbers follow the Italian scale

FOOTWEAR = re.compile(
    r"(?<![a-z])(?:sneakers?|shoes?|boots?|booties|loafers?|sandals?|slides|mules?|clogs?|derbys?|derbies|oxfords?|"
    r"brogues?|trainers?|kicks|heels|pumps|espadrilles|slippers?|footwear|geobaskets?|ramones|dunks?|"
    r"tabi(?! ?(?:socks?|bag|wallet|tee|shirt))|jumbo ?lace|bozo|creepers?|kiss ?boots?|high[- ]?tops?|low[- ]?tops?)(?![a-z])|"
    r"スニーカー|シューズ|ブーツ|靴|サンダル|ローファー|パンプス|スリッポン|ハイカット|ローカット|ジオバスケット|ラモーンズ|"
    r"운동화|스니커즈|신발|부츠|구두|샌들|로퍼|슬리퍼|슬립온|하이탑|로우탑|지오바스켓|라몬즈|타비", re.I)
BOTTOMS = re.compile(
    r"(?<![a-z])(?:pants|trousers|jeans|denim(?! (?:jacket|shirt|vest))|shorts|slacks|chinos|cargos?|joggers|"
    r"sweatpants|skirts?|leggings|bottoms?)(?![a-z])|パンツ|ジーンズ|スラックス|ショーツ|スカート|바지|팬츠|청바지|슬랙스|반바지|스커트",
    re.I)
_JP_PLATFORMS = ("yahoo", "rakuma", "mercari", "2nd street", "kindal", "trefac")
_KR_PLATFORMS = ("bunjang",)


def _text(l):
    return " ".join(str(l.get(k) or "") for k in ("title", "title_en", "extra", "category"))


def is_footwear(l):
    """Shoes, boots, sandals... from the title (any language), English title or the platform's category text."""
    return bool(FOOTWEAR.search(_text(l)) or any(s in ("cm",) for s, _ in size_tokens(l.get("size") or "", field=True)))


def is_bottoms(l):
    return bool(BOTTOMS.search(_text(l)))


def _cm(sys_, v):
    a, b, lo, hi = SHOE_SYSTEMS[sys_]
    return round(a * v + b, 3) if lo <= v <= hi else None


def shoe_size(sys_, v, gender="", footwear=True):
    """(system, foot-length cm) for one size token, or None when it is not a shoe size. Bare numbers are read by
    range on footwear only: 34-50 EU, 3-16 US, 20-33 JP cm, 200-330 KR mm. US sizes on a women's listing (or a
    women's filter) are read as US women's."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    s = None
    if sys_ == "cm" or (sys_ == "jp" and v >= 20):
        s = "cm"
    elif sys_ in ("kr", "usw"):
        s = sys_
    elif footwear and sys_ in ("us", "uk"):
        s = sys_
    elif footwear and sys_ in ("eu", "it", "fr", "de"):
        s = "eu"
    elif footwear and sys_ == "":
        s = "eu" if 34 <= v <= 50 else "us" if 3 <= v <= 16 else "cm" if 20 <= v <= 33 else "kr" if 200 <= v <= 330 else None
    if s == "us" and gender == "womens":
        s = "usw"
    c = _cm(s, v) if s else None
    return (s, c) if c is not None else None


def _letter_for(sys_, v, gender, platform=""):
    """Letter size for a clothing number, or None."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != int(f):
        return None
    n, women = int(f), gender == "womens"
    table = WOMENS_LETTERS if women else MENS_LETTERS
    sys_ = _SYS_ALIAS.get(sys_, sys_)
    if sys_ == "":                                   # bare number on a clothing size field / title
        plat = (platform or "").lower()
        if n >= 85:
            sys_ = "kr"
        elif women and (n in (55, 66, 77, 88) or (n == 44 and any(p in plat for p in _KR_PLATFORMS))):
            sys_ = "kr"
        elif n <= 5:
            sys_ = "us" if women and n % 2 == 0 and ("poshmark" in plat or "vsp" in plat) else "jp"
        elif women and 6 <= n <= 16 and n % 2 == 0 and ("poshmark" in plat or "vsp" in plat):
            sys_ = "us"
        else:
            sys_ = "it"
    if sys_ == "us" and not women:
        return None
    return (table.get(sys_) or {}).get(n)


def size_profile(l, gender=None):
    """Everything the size filter needs for one listing: {'tokens', 'shoes': [(sys, cm)], 'letters', 'footwear'}.
    Literal tokens come from the size field (or the title as a fallback); shoes are converted to cm; clothing numbers
    (IT 48, JP 2, KR 95, KR women's 66...) get their letter size."""
    gender = gender if gender is not None else infer_gender(l)
    shoe = is_footwear(l)
    toks = (size_tokens(l.get("size") or "", field=True) or size_tokens(l.get("title") or "", shoe=shoe)
            or (size_tokens(l["title_en"], shoe=shoe) if l.get("title_en") and l["title_en"] != l.get("title") else set()))
    shoes, letters = [], set()
    for s, v in toks:
        if s == "w":
            continue
        ss = shoe_size(s, v, gender, shoe)
        if ss and ss not in shoes:
            shoes.append(ss)
    if not shoe and not is_bottoms(l):
        for s, v in toks:
            if s in ("w", "cm") or (s == "" and not v[:1].isdigit()):
                continue
            if s == "kr" and float(v) >= 200:
                continue
            le = _letter_for(s, v, gender, l.get("platform"))
            if le:
                letters.add(le)
        letters -= {v for s, v in toks if s == ""}
    return {"tokens": toks, "shoes": shoes, "letters": letters, "footwear": shoe}


def listing_sizes(l):
    """Tokens for a listing: the size field wins; the title is only a fallback. Converted letter sizes are included."""
    p = size_profile(l)
    return p["tokens"] | {("", x) for x in p["letters"]}


def parse_wanted(wanted, gender=""):
    """'42, US 9, M/L, one size' -> set of tokens (comma / semicolon separated). Clothing numbers in an explicit
    system ('IT 48', 'JP 2', 'KR 95') also want their letter size."""
    out = set()
    for piece in re.split(r"[,;、]+", wanted or ""):
        piece = piece.strip()
        if piece:
            out |= size_tokens(piece, field=True)
    for s, v in list(out):
        if s in ("it", "jp", "kr", "jpw", "fr") or (s == "" and v.isdigit() and 85 <= int(v) <= 115):
            le = _letter_for(s, v, gender)
            if le:
                out.add(("", le))
    return out


def wanted_shoes(want, gender=""):
    """Shoe interpretations of the wanted tokens: [(sys, cm)]. The visitor's own unit is unknown, so a bare number
    is read by range (42 -> EU, 9 -> US, 27.5 -> JP cm, 270 -> KR mm)."""
    out = []
    for s, v in want:
        ss = shoe_size(s, v, gender, True)
        if ss and ss not in out:
            out.append(ss)
    return out


def tokens_match(have, want):
    for ws, wv in want:
        for hs, hv in have:
            if wv.lower() == hv.lower() and (ws == hs or not ws or not hs):
                return True
    return False


def shoes_match(have, want):
    """Same system: equal size. Different systems: within SHOE_TOL cm of foot length."""
    for ws, wc in want:
        for hs, hc in have:
            if (abs(wc - hc) < 1e-6) if ws == hs else (abs(wc - hc) <= SHOE_TOL + 1e-6):
                return True
    return False


def size_match(listing, wanted, gender=""):
    """True/False, or None when the listing shows no size at all. wanted: '42, 43, US 9, M, 27cm, KR 270'.
    gender: the visitor's gender filter ('womens' reads 'US 8' as women's US 8)."""
    want = parse_wanted(wanted, gender)
    if not want:
        return True
    p = size_profile(listing)
    have = p["tokens"] | {("", x) for x in p["letters"]}
    if not have:
        return None
    return tokens_match(have, want) or shoes_match(p["shoes"], wanted_shoes(want, gender))


def _half(x):
    return _num(round(x * 2) / 2)


def shoe_equiv(sys_, cm, gender=""):
    """{'US': '9', 'EU': '42', 'UK': '8', 'JP': '27', 'KR': '270'} for a foot length (US W for women's)."""
    us = "usw" if gender == "womens" else "us"
    out = {}
    for s, label in SHOE_LABELS:
        if s in ("us", "usw") and s != us:
            continue
        a, b, lo, hi = SHOE_SYSTEMS[s]
        v = (cm - b) / a
        if s == "kr":
            v = round(v / 5) * 5
            val = str(int(v))
        else:
            val = _half(v)
        if lo <= float(val) <= hi:
            out[label] = val
    return out


def size_equiv(l, gender=None):
    """Short 'converted size' label for display: '≈ US 9 · EU 42 · UK 8 · JP 27 · KR 270' for shoes, '≈ M' for clothing
    in IT / JP / KR numbers, '' when there is nothing to add. Systems the listing's size field already shows are left
    out; when the size was only found in the title (no size field) every system is listed."""
    gender = gender if gender is not None else infer_gender(l)
    p = size_profile(l, gender)
    if p["shoes"]:
        s, cm = p["shoes"][0]
        own = {x for x, _ in p["shoes"]} if (l.get("size") or "").strip() else set()
        own_labels = {lab for x, lab in SHOE_LABELS if x in own}
        eq = shoe_equiv(s, cm, gender)
        parts = [f"{k} {v}" for k, v in eq.items() if k not in own_labels]
        return "≈ " + " · ".join(parts) if parts else ""
    if p["letters"]:
        return "≈ " + "/".join(sorted(p["letters"], key=lambda x: _LETTER_ORDER.get(x, 99)))
    return ""


_LETTER_ORDER = {k: i for i, k in enumerate(("XXXS", "XXS", "XS", "S", "M", "L", "XL", "XXL", "3XL", "4XL"))}


def size_attr(l):
    """Canonical tokens for a data-size attribute ('m eu:42 32 fc:eu:27'), read back by the page's JS.
    fc:<system>:<cm> carries a shoe size's foot length for cross-system matching."""
    p = size_profile(l)
    toks = {(f"{s}:{v}" if s else v).lower() for s, v in p["tokens"] | {("", x) for x in p["letters"]}}
    toks |= {f"fc:{s}:{c:g}" for s, c in p["shoes"]}
    return " ".join(sorted(toks))


def js_config():
    """Conversion tables for the in-page size filter (search page), so Python and JS share one source of truth."""
    return {"shoe": SHOE_SYSTEMS, "tol": SHOE_TOL,
            "mens": {k: {str(n): x for n, x in v.items()} for k, v in MENS_LETTERS.items()},
            "womens": {k: {str(n): x for n, x in v.items()} for k, v in WOMENS_LETTERS.items()}}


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
            "min_price": lo, "max_price": hi, "auction": flag("auction"),
            "platform": re.sub(r"\s+", " ", str(args.get("platform") or "").replace("+", " ").strip())[:40]}


def active(f):
    return bool(f.get("gender") or f.get("size") or f.get("q") or f.get("min_price") is not None
                or f.get("max_price") is not None or f.get("auction") or f.get("platform"))


def haystack(l):
    """Lower-cased searchable text of a listing: original title, English title, brand, seller and marketplace."""
    return " ".join(str(l.get(k) or "") for k in ("title", "title_en", "brand", "seller", "platform")).lower()


def q_ok(text, q):
    """The quick search (words, synonyms, -exclude, "phrase", OR) matches `text`. See query.py."""
    return query.matches(text, q)


def fix_q(f, texts=()):
    """Fix misspelt words that match none of `texts`: sets f['q_used'] (what is searched) and returns f."""
    if f.get("q") and "q_used" not in f:
        f["q_used"] = query.correct(f["q"], texts) or f["q"]
    return f


def corrected(f):
    """The corrected search text when it differs from what was typed, else None."""
    return f["q_used"] if f.get("q_used") and f["q_used"] != f.get("q") else None


def match_tier(l, q):
    """How good a match the listing is (query.score tiers: 2 = the real thing, 1 = loose)."""
    tier = query.score(q, " ".join(str(l.get(k) or "") for k in ("title", "title_en", "brand")),
                       f"{l.get('seller') or ''} {l.get('platform') or ''}")[2]
    return borrowed_tier(l, q, tier)


@functools.lru_cache(256)
def _brand_in(q):
    return taxonomy.find_brand(q)


def borrowed_tier(l, q, tier):
    """Another maker's item with the searched brand added to its title ranks below every real match."""
    return 0 if tier > 0 and filters.borrowed_brand(l.get("title"), _brand_in(q), q) else tier


def price_ok(price, lo, hi):
    if lo is None and hi is None:
        return True
    try:
        p = float(price)
    except (TypeError, ValueError):
        return False
    return p == p and (lo is None or p >= lo) and (hi is None or p <= hi)


def is_live_auction(l):
    """A live (not yet ended) auction: the 'Auctions only' filter keeps these."""
    a = l.get("auction")
    if not (isinstance(a, dict) and a.get("ends_at")):
        return False
    return float(a["ends_at"]) > time.time()


def platform_ok(platform, wanted):
    return not wanted or (platform or "").lower() == wanted.lower()


def row_ok(l, f):
    if not platform_ok(l.get("platform"), f.get("platform")):
        return False
    if f.get("auction") and not is_live_auction(l):
        return False
    if f.get("q") and not q_ok(haystack(l), f.get("q_used") or f["q"]):
        return False
    if not price_ok(l.get("price"), f.get("min_price"), f.get("max_price")):
        return False
    if f.get("gender") and not gender_ok(infer_gender(l), f["gender"], f.get("strict")):
        return False
    if f.get("size"):
        sm = size_match(l, f["size"], f.get("gender") or "")
        if sm is False or (sm is None and not f.get("unk")):
            return False
    return True


def annotate(rows):
    """Add the normalised `gender`, `size_attr`, converted `size_eq` ('≈ US 9 · EU 42') and lower-cased `q_attr` to each
    row (display, JSON and data-* attributes)."""
    for r in rows:
        r["gender"] = infer_gender(r)
        r["size_attr"] = size_attr(r)
        r["size_eq"] = size_equiv(r, r["gender"])
        r["q_attr"] = haystack(r)
    return rows


def apply(rows, f):
    """Annotate + filter. With search words, misspellings are fixed and rows get `tier` (see sorting.cheapest_match)."""
    rows = annotate(list(rows))
    if f.get("q"):
        fix_q(f, [r["q_attr"] for r in rows])
    rows = [r for r in rows if row_ok(r, f)] if active(f) else rows
    if f.get("q"):
        for r in rows:
            r["tier"] = match_tier(r, f["q_used"])
    return rows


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
    if f.get("auction"):
        p.append(("auction", "1"))
    if f.get("platform"):
        p.append(("platform", f["platform"]))
    return p


def price_label(lo, hi):
    if lo is not None and hi is not None:
        return f"${lo:,.0f}–${hi:,.0f}"
    return f"≥ ${lo:,.0f}" if lo is not None else f"≤ ${hi:,.0f}"


SIZE_SUGGESTIONS = ["XS", "S", "M", "L", "XL", "XXL", "One size", "28", "30", "32", "34", "36", "38", "40", "42", "43", "44",
                    "46", "48", "50", "US 8", "US 9", "US 10", "US 11", "W 8", "EU 41", "EU 42", "EU 43", "EU 44", "27cm", "27.5cm",
                    "28cm", "KR 270", "KR 280", "IT 48", "JP 2", "KR 95", "KR 100"]
