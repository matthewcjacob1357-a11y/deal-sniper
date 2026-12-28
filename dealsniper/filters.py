"""Noise filtering for fashion resale: the gap keyword-alert tools leave open.
Every listing is classified before it can enter the comp pool or fire an alert."""
import re

# Accessory-only / partial / packaging listings (title).
ACCESSORY = re.compile(
    r"\b(box only|empty box|(?:original |og )?box (?:and|&) (?:papers|tags)(?: only)?|shoe ?box|"
    r"dust ?bags?|dustbag|garment bag|shopping bag|gift bag|paper bag|tissue paper|hangers?|"
    r"tags? only|receipt only|care card|authenticity card|"
    r"(?:shoe ?)?laces?(?: only)?|シューレース|替え?紐|互換|insoles?|shoe trees?|sole protectors?|crep protect|"
    r"keychains?|key ?chain|stickers?|decals?|posters?|lookbooks?|catalogs?|magazines?|"
    r"(?:replacement|extra|spare) (?:strap|laces|buttons?|zippers?)|buttons? only|patch(?:es)? only|"
    r"pins? only|cleaning kit|sample fabric|swatch)\b", re.I)

# Clear "not a working/complete item" language.
BROKEN = re.compile(
    r"\b(for parts|as[- ]is|destroyed|unwearable|left (?:shoe|foot) only|right (?:shoe|foot) only|"
    r"single shoe|one shoe|missing (?:left|right|one)|ripped apart|for repair)\b", re.I)

# Flaws: still a real item, but condition (and confidence) drops.
FLAW = re.compile(
    r"\b(stain(?:s|ed)?|holes?|tears?|torn|rips?|ripped|pilling|pilled|fad(?:ed|ing)|"
    r"discolou?r(?:ed|ation)|yellow(?:ed|ing)|cracked|peeling|sole separation|heel drag|"
    r"needs (?:cleaning|repair)|thrashed|beat(?:er)?s?|flaws?|flawed|damaged?)\b", re.I)

# Counterfeit language. Context-aware so colourways and real lines pass.
FAKE = re.compile(
    r"(\breps?\b|\b1[:.]1\b|\bua\b|unauthori[sz]ed|\bdupe\b|\binspired\b|"
    r"mirror (?:quality|grade|copy)|\bnot (?:authentic|genuine|real)\b|\bfake\b|\bbootleg\b|"
    r"\blook ?alike\b|\bknock ?off\b|\b(?:pk|lj|og|top|g5|h12|m) ?batch\b|\bbatch\b|\bclone\b|"
    r"\bcustom(?:ized)?\b(?= (?:tabi|gat|geobasket|ramone))|\bstyle\b(?= (?:sneakers?|shoes?|boots?|jacket))|"
    r"\bifykyk\b|\bbudget (?:version|pair)\b|\breplica\b)", re.I)   # ifykyk = rep-community wink
# "Replica" is a real Maison Margiela line (Replica GAT sneakers, fragrances).
_MARGIELA = re.compile(r"margiela|\bmmm\b|\bmm6\b|マルジェラ", re.I)

WANTED = re.compile(r"^\s*\[?\s*(iso|wtb|wtt|looking for|want(?:ed)? to buy|in search of|trade only)\b|"
                    r"\b(wtb|iso)\b\s*[:\-]", re.I)

KIDS = re.compile(r"\b(kids?|toddler|baby|infant|little (?:boy|girl|kid)|big kid|youth|grade school|\(gs\)|\btd\b)|キッズ|子供", re.I)

# Several different model names in one title = keyword stuffing for search traffic.
def keyword_stuffed(title, models=("alpha", "beta", "gamma", "theta", "zeta", "atom", "squamish", "ベータ", "シータ", "ガンマ", "スコーミッシュ"), limit=3):
    t = (title or "").lower()
    return sum(1 for m in models if m in t) >= limit


RENTAL = re.compile(r"\b(rent(?:al)?|lease|deposit only|pre-?order|preorder|proxy service)\b", re.I)

COND_MAP = [
    (re.compile(r"\b(nwt|bnib|bnwt|brand new|new with tags|deadstock|\bds\b|unworn|never worn|新品|未使用)", re.I), "New"),
    (re.compile(r"\b(like new|mint|worn once|worn twice|excellent|lnib|9/10|10/10|9\.5/10|美品)", re.I), "Like new"),
    (re.compile(r"\b(good condition|gently used|lightly worn|8/10|7/10|great condition)\b", re.I), "Used - good"),
    (re.compile(r"\b(fair|well worn|heavily worn|6/10|5/10)\b", re.I), "Used - fair"),
]


def parse_condition(text, declared="Not specified"):
    if FLAW.search(text or ""):
        return "Flawed"
    if declared and declared != "Not specified":
        return declared
    for rx, label in COND_MAP:
        if rx.search(text or ""):
            return label
    return "Not specified"


def is_fake(text):
    text = text or ""
    hits = [m.group(0).lower() for m in FAKE.finditer(text)]
    if not hits:
        return False
    if all(h == "replica" for h in hits) and _MARGIELA.search(text):
        return False
    return True


# ---------------------------------------------------------------- sizes
_ALPHA = {"xxs": "XXS", "xs": "XS", "s": "S", "small": "S", "m": "M", "medium": "M", "l": "L", "large": "L",
          "xl": "XL", "xxl": "XXL", "2xl": "XXL", "x-large": "XL", "x-small": "XS"}


def norm_sizes(text):
    """Pull size tokens out of a size field or title: '43', '10', '10.5', 'M', 'IT 48', '27cm'."""
    t = (text or "").lower()
    out = set()
    for m in re.finditer(r"(?:\b(?:eu|it|fr|us|uk|size|sz|sze|mens|men'?s|w)\s*:?\s*)?(?<![/\d.])\b(\d{1,2}(?:\.5)?)\b(?![.\d])(?!\s*(?:/10|%|mm|cm|gb|oz|ml))", t):
        n = float(m.group(1))
        if 4 <= n <= 60:
            out.add(m.group(1).rstrip("0").rstrip(".") if "." in m.group(1) else m.group(1))
    for m in re.finditer(r"\b(\d{2}(?:\.5)?)\s*cm\b", t):  # JP shoe sizes -> keep as cm token
        out.add(m.group(1) + "cm")
    for m in re.finditer(r"\b(xxs|xs|s|m|l|xl|xxl|2xl|small|medium|large|x-large|x-small)\b", t):
        out.add(_ALPHA[m.group(1)])
    return out


def size_match(listing, wanted):
    """None = size unknown, True/False otherwise. wanted: comma list ('42, 43, US 9, M'). See facets.size_match."""
    from .facets import size_match as _size_match
    return _size_match(listing, wanted)


# ---------------------------------------------------------------- classify
def _terms(s):
    return [t.strip().lower() for t in (s or "").split(",") if t.strip()]


def matches_terms(title, must_include):
    """must_include: comma-separated groups, each group 'a|b' = any of. All groups required."""
    t = (title or "").lower()
    for grp in _terms(must_include):
        if not any(alt.strip() and alt.strip() in t for alt in grp.split("|")):
            return False
    return True


# Japanese "X風" / "X似" / "Xタイプ" = "X-style / looks like X" (not the real item)
LOOKALIKE = re.compile(r"[\u30a0-\u30ffA-Za-z]{2,}\s?(?:(?:風|似)(?![合通呂景味顔])|(?:っぽい|タイプ)(?![\u4e00-\u9fff]))|オマージュ|homage")


# Mass-market makers whose sellers add a designer's name for search traffic ("adidas BW ARMY ... マルジェラ"),
# with the designers each has really worked with.
_MAKERS = {
    "Adidas": (r"adidas|アディダス|아디다스", "Rick Owens|Raf Simons|Yohji Yamamoto|Gucci|Prada|Balenciaga|Moncler|Yeezy|Bape|Kith|Palace|"
               "Essentials|Stella McCartney|Supreme|Junya Watanabe|Undercover"),
    "Nike": (r"nike|ナイキ|나이키", "Off-White|Comme des Garçons|Sacai|Undercover|Supreme|Stüssy|Dior|Louis Vuitton|Essentials|Bape|Kith|"
             "Junya Watanabe|Corteiz|Levi's|Stone Island|Yohji Yamamoto|Patagonia"),
    "New Balance": (r"new balance|ニューバランス|뉴발란스", "Comme des Garçons|Junya Watanabe|Stone Island|Kith|Stüssy|Supreme|Our Legacy|"
                    "Salomon|Bape|Issey Miyake|Levi's|Yohji Yamamoto"),
    "Reebok": (r"reebok|リーボック|리복", "Maison Margiela|Vivienne Westwood|Bape|Kith|Gucci|Palace|Junya Watanabe|Adidas"),
    "Converse": (r"converse|コンバース|컨버스", "Maison Margiela|Rick Owens|Comme des Garçons|Off-White|Stüssy|Essentials|Undercover|"
                 "Kith|Golden Goose|Junya Watanabe|Number (N)ine"),
    "Vans": (r"vans|バンズ|반스", "Supreme|Stüssy|Kith|Bape|Palace|Undercover|Comme des Garçons|Junya Watanabe|Raf Simons"),
    "Puma": (r"puma|プーマ|푸마", "Alexander McQueen|Balenciaga|Jil Sander|Kith|Bape|Undercover|Palace"),
    "Asics": (r"asics|アシックス|아식스", "Vivienne Westwood|Kith|Comme des Garçons|Issey Miyake|Bape"),
    "Zara / Uniqlo": (r"zara|uniqlo|ユニクロ|유니클로", "Jil Sander|Lemaire|Undercover|Comme des Garçons"),
    # army-surplus and reproduction German trainers (Margiela's "Replica" was copied from them)
    "Army trainer": (r"bw sport|bundeswehr|reproduct\w*", ""),
}
_LATIN = r"(?<![a-z0-9])(?:%s)(?![a-z0-9])"
_MAKERS = {k: (re.compile(_LATIN % rx, re.I), frozenset(c.split("|"))) for k, (rx, c) in _MAKERS.items()}
_COLLAB = re.compile(r"(?<![a-z0-9])(?:by|collab\w*)(?![a-z0-9])|コラボ|콜라보|別注", re.I)
_TIMES = re.compile(r"^\s*[x×✕](?![a-z])|(?<![a-z])[x×✕]\s*$", re.I)   # right next to a name: "Nike x Margiela", not "黒xガム"


def borrowed_brand(title, brand, wanted=""):
    """The other maker (or '') when a title names it first and `brand` only afterwards, e.g. an Adidas shoe tagged 'Margiela'.
    Real collaborations, titles that say it is one, and searches that ask for that maker (`wanted`) are left alone."""
    from . import taxonomy
    if brand not in taxonomy.BRANDS:
        return ""
    t = taxonomy.norm(title)
    names = [taxonomy.norm(brand), *map(taxonomy.norm, taxonomy.BRANDS[brand][0]), taxonomy.norm(taxonomy.BRANDS[brand][3])]
    at = min((i for i in (t.find(n) for n in names if n) if i >= 0), default=-1)
    if at < 0 or _COLLAB.search(t):
        return ""
    for maker, (rx, collabs) in _MAKERS.items():
        m = rx.search(t)
        if m and m.start() < at and not _TIMES.search(t[m.end():at]) and brand != maker and brand not in collabs and not rx.search(wanted or ""):
            return maker
    return ""


def classify(listing, watch):
    """Return (ok, reason). reason is '' when ok. ok=False keeps it out of comps and alerts."""
    title = listing.get("title") or ""
    text = f"{title} {listing.get('extra') or ''}"
    if (listing.get("price") or 0) <= 0:
        return False, "no price"
    if WANTED.search(title):
        return False, "wanted/ISO post"
    en = listing.get("title_en") or ""   # auto-translated title: a JP/KR listing can satisfy an English must_include
    if not (matches_terms(title, watch.get("must_include")) or (en and matches_terms(f"{title} {en}", watch.get("must_include")))):
        return False, "not the item"
    for neg in _terms(watch.get("exclude")):
        if neg in title.lower() or (en and neg in en.lower()):
            return False, f"excluded term '{neg}'"
    if is_fake(text):
        return False, "replica/fake wording"
    if LOOKALIKE.search(title):
        return False, "lookalike ('-style' / '-like' item)"
    if BROKEN.search(title):
        return False, "incomplete / for parts"
    if ACCESSORY.search(title):
        return False, "accessory / packaging only"
    if RENTAL.search(title):
        return False, "rental/pre-order/proxy"
    if KIDS.search(text) and "kid" not in (watch.get("must_include") or "").lower():
        return False, "kids' size"
    if keyword_stuffed(title):
        return False, "keyword-stuffed title"
    return True, ""


# ---------------------------------------------------------------- counterfeit clusters
# Seen live on Poshmark (Arc'teryx Alpha SV, 2026-12-11): one seller with 7+ "NWT"
# copies at $250, and 10+ different sellers posting the same templated title at
# $269-$290 (retail ~$900). Keyword filters can't see this; batch-level checks can.
def _sig(title):
    t = re.sub(r"[\u2010-\u2015]", "-", (title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


NEWISH = {"New", "New with tags", "New (boutique)", "Like new"}


def suspect_flags(listings, retail=None, bulk_seller_min=3, template_min=3, fake_retail_ratio=0.35):
    """Return {listing_id: reason} for listings that look like counterfeit stock."""
    flags, by_seller, by_sig = {}, {}, {}
    for l in listings:
        if l.get("seller"):
            by_seller.setdefault((l["platform"], l["seller"]), []).append(l)
        by_sig.setdefault(_sig(l.get("title")), set()).add(l.get("seller") or l["id"])
    for (_, seller), items in by_seller.items():
        newish = [x for x in items if x.get("condition") in NEWISH]
        if len(newish) >= bulk_seller_min:
            for x in newish:
                flags[x["id"]] = f"bulk 'new' stock from one seller ({len(newish)} listings)"
    for l in listings:
        if len(by_sig.get(_sig(l.get("title")), ())) >= template_min:
            flags.setdefault(l["id"], "same templated title from 3+ sellers")
        if re.search(r"[\u2011]", l.get("title") or ""):
            flags.setdefault(l["id"], "machine-generated title (non-breaking hyphens)")
        if retail and l.get("condition") in NEWISH and l["price"] < fake_retail_ratio * float(retail):
            flags.setdefault(l["id"], f"'new' at under {int(fake_retail_ratio*100)}% of retail")
    return flags
