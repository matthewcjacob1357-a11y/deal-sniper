"""Item search: one query language and matcher for every place a visitor can type words.

    stone island jacket      every word must match (any order)
    "ghost piece"            exact phrase, no synonyms or typo fixing
    -kids                    leave out listings that say this
    hoodie OR crewneck       either one (also hoodie|crewneck)

Matching ignores case, accents, apostrophes and hyphens (arcteryx = Arc'teryx, xt6 = XT-6), handles plurals,
synonyms (tee = t-shirt, tnf = The North Face) and the Japanese / Korean names of brands, garments and colours, so an
untranslated listing is still found. `correct` fixes a misspelt word when it would otherwise find nothing.

templates/_qmatch.html is the same matcher in JS for the instant filters on /search and /saved; it reads its word lists
from `js_config`. tests/test_query.py runs both on the same cases: change them together."""
import re, unicodedata
from functools import lru_cache

from . import taxonomy, translate

STOP = frozenset("the a an for with and by in of".split())
WHOLE = frozenset(("men", "mens", "man"))      # never a prefix / part of another word (wo-mens)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
# Longer foreign words that contain a shorter one meaning something else (German trainer vs. sweatshirt, shell vs. hoodie)
_APOS, _PUNCT = re.compile(r"['’‘`´]"), re.compile(r"[\W_]+")
MASK = ("ジャーマントレーナー", "マウンテンパーカー")


def norm(s):
    """'Arc'teryx  T-Shirt' -> 'arcteryx t shirt'; accents folded, kana / hangul kept."""
    s = s or ""
    if not s.isascii():
        s = "".join(c if c.isascii() else taxonomy._fold(c) for c in unicodedata.normalize("NFKC", s).lower())
    return _PUNCT.sub(" ", _APOS.sub("", s.lower())).strip()


def singular(w):
    if re.search(r"(?:ss|sh|ch|x)es$", w):
        return w[:-2]
    return w[:-1] if len(w) >= 4 and w.endswith("s") and not w.endswith("ss") else w


# ---------------------------------------------------------------- word lists
GROUPS = [
    # garments, materials, colours
    ["hoodie", "hoody", "hooded"], ["t-shirt", "tee", "tshirt"], ["pants", "trousers", "slacks"], ["sneakers", "trainers"],
    ["sweater", "jumper", "knitwear"], ["puffer", "puffy", "down jacket"], ["jacket", "jkt"], ["crewneck", "crew neck"],
    ["leather jacket", "biker jacket", "riders jacket"], ["backpack", "rucksack"], ["gore-tex", "goretex", "gtx"],
    ["grey", "gray"], ["black", "blk"], ["white", "wht"],
    ["german army trainer", "gat", "german trainer", "german army"],
    # brand names people shorten
    ["the north face", "north face", "tnf"], ["comme des garcons", "cdg"], ["louis vuitton", "lv"],
    ["saint laurent", "ysl"], ["maison margiela", "margiela", "mmm"], ["maison mihara yasuhiro", "mihara", "mmy"],
    ["fear of god", "fog"], ["stone island", "stoney"], ["bape", "a bathing ape", "bathing ape"], ["corteiz", "crtz"],
    ["dr martens", "doc martens"], ["alexander mcqueen", "mcqueen"], ["gallery dept", "gallery department"],
    ["number nine", "number n ine"], ["vivienne westwood", "westwood"], ["yohji yamamoto", "yohji"],
    ["acne studios", "acne"], ["bottega veneta", "bottega"], ["off-white", "offwhite"],
]
# model names -> Japanese (also used to write the Yahoo JP / Rakuma query)
MODELS_JP = {"geobasket": "ジオバスケット", "ramones": "ラモーンズ", "nuptse": "ヌプシ", "tabi": "タビ", "dunk": "ダンク", "jordan": "ジョーダン",
             "air force": "エアフォース", "air max": "エアマックス", "samba": "サンバ", "gazelle": "ガゼル", "superstar": "スーパースター",
             "german army trainer": "ジャーマントレーナー", "gat": "ジャーマントレーナー"}
# translate.WORDS entries worth matching on (its sale wording and gender words are left out: gender has its own filter)
_WORDS_OK = frozenset(norm(w) for w in (
    "jacket|coat|trench|down|hoodie|sweatshirt|T-shirt|shirt|knit|sweater|cardigan|vest|pants|denim|slacks|shorts|skirt|"
    "dress|sneakers|boots|sandals|loafers|shoes|bag|backpack|wallet|mountain parka|mountain jacket|riders jacket|leather|"
    "nylon|cotton|wool|Gore-Tex|mules|skeleton|puffer|German Trainer|German army trainer|America's Cup|black|white|blue|navy|"
    "red|green|khaki|beige|brown|gray|pink|yellow|orange|purple|silver|gold|olive|kids").split("|"))
_JP_AMBIGUOUS = {"Kith", "Yeezy", "Sp5der"}      # their Japanese names are everyday words


def _key(words):
    """Dictionary key of a phrase: stop words dropped, last word singular."""
    ws = [w for w in norm(words).split() if w not in STOP] or norm(words).split()
    return " ".join(ws[:-1] + [singular(ws[-1])]) if ws else ""


def _build():
    syn = {}

    def add(key, alts):
        have = syn.setdefault(_key(key), [])
        have += [a for a in map(norm, alts) if a and a not in have and a != norm(key)]
    for g in GROUPS:
        for w in g:
            add(w, g)
    foreign = [(en, f) for f, en in translate.BRANDS.items()]
    foreign += [(en, f) for f, en in translate.WORDS.items() if norm(en) in _WORDS_OK]
    foreign += [(b, v[3]) for b, v in taxonomy.BRANDS.items() if b not in _JP_AMBIGUOUS]
    foreign += [(v[1], v[2]) for k, v in taxonomy.CATEGORIES.items() if k != "jeans"]    # デニム alone is any denim
    foreign += [(v[1], v[2]) for v in taxonomy.COLORS.values()] + list(MODELS_JP.items())
    for en, f in foreign:
        if en and len(f) > 1 or re.fullmatch(r"[\u4e00-\u9fff]", f or ""):    # one kanji (黒) is a word, one hangul isn't
            add(en, [f])
    # members of a group share each other's foreign names ('cdg' finds コムデギャルソン)
    for g in GROUPS:
        fs = [a for w in g for a in syn[_key(w)] if _CJK.search(a)]
        for w in g:
            add(w, fs)
    words = set()
    for text in [*syn, *(a for v in syn.values() for a in v), *taxonomy.STYLES,
                 *(x for k, v in taxonomy.CATEGORIES.items() for x in (k, v[1])),
                 *(x for b, v in taxonomy.BRANDS.items() for x in [b, *v[0]])]:
        words |= {w for w in norm(text).split() if len(w) >= 4 and w.isascii() and w.isalpha()}
    return syn, sorted(words)


SYN, VOCAB = _build()
_MAXLEN = max(len(k.split()) for k in SYN)


# ---------------------------------------------------------------- parsing
_TOK = re.compile(r'(-?)"([^"]*)"|(\S+)')


def _items(q):
    """[{neg, exact, text, raw, alt}]; alt = joined to the previous item by OR."""
    q = re.sub(r"[“”„″]", '"', q or "").replace("|", " OR ")
    out, alt = [], False
    for m in _TOK.finditer(q):
        if m.group(3) == "OR":
            alt = bool(out)
            continue
        raw = m.group(0)
        if m.group(2) is not None:
            neg, exact, text = bool(m.group(1)), True, m.group(2)
        else:
            neg, exact, text = raw[0] in "-−" and len(raw) > 1, False, raw
        text = norm(text)
        if text:
            out.append({"neg": neg, "exact": exact, "text": text, "raw": raw, "alt": alt and not neg})
        alt = False
    plain = [i for i in out if i["exact"] or i["neg"] or i["text"] not in STOP]
    return plain or out


def _unit(texts, exact=False):
    """One thing to look for. own: the typed words (+ singular); syn: other names for it; words: typed separately."""
    text = " ".join(texts)
    if exact:
        return {"exact": True, "own": [text.replace(" ", "")], "syn": [], "words": []}
    own = [text] if text in WHOLE else list(dict.fromkeys([text, singular(text)]))
    if text in WHOLE:
        own = ["men", "mens"]
    return {"exact": False, "own": [o.replace(" ", "") for o in own], "syn": [a.replace(" ", "") for a in SYN.get(_key(text), [])],
            "words": [_unit([t]) for t in texts] if len(texts) > 1 else []}


@lru_cache(maxsize=256)
def parse(q):
    """-> (clauses, excluded): every clause is a list of alternative units, at least one of which must match."""
    items, clauses, neg, i = _items(q), [], [], 0
    while i < len(items):
        it, n = items[i], 1
        if not it["exact"] and not it["neg"]:      # longest known phrase starting here ('north face', 'german army trainer')
            for k in range(min(_MAXLEN, len(items) - i), 1, -1):
                run = items[i:i + k]
                if not any(r["exact"] or r["neg"] or (r["alt"] and r is not it) for r in run) and \
                        _key(" ".join(r["text"] for r in run)) in SYN:
                    n = k
                    break
        u = _unit([r["text"] for r in items[i:i + n]], it["exact"])
        if it["neg"]:
            neg.append(u)
        elif it["alt"] and clauses:
            clauses[-1].append(u)
        else:
            clauses.append([u])
        i += n
    return clauses, neg


def plain(q):
    """The words to send to a marketplace's own search box: no exclusions or operators, first choice of each OR."""
    return " ".join(i["text"] if i["exact"] else i["raw"] for i in _items(q) if not i["neg"] and not i["alt"])


# ---------------------------------------------------------------- matching
@lru_cache(maxsize=4096)
def _text(s):
    n = norm(s)
    solid = n.replace(" ", "") if _CJK.search(n) else ""
    masked = solid
    for m in MASK:
        masked = masked.replace(m, " ")
    return n.split(), solid, masked


def _word(c, text, whole=False, inside=True):
    """How well `c` (no spaces) matches: 1 whole word(s), 0.8 start of a word, 0.5 inside a word, 0 no match."""
    toks, solid, masked = text
    if _CJK.search(c):
        return 1.0 if c in (solid if any(m in c for m in MASK) else masked) else 0.0
    whole = whole or c in WHOLE
    best = 0.0
    for i in range(len(toks)):
        if toks[i][0] != c[0]:
            continue
        j, k = toks[i], i + 1      # words are joined until long enough: 'geobasket' finds 'geo basket', 'xt6' finds 'xt 6'
        while len(j) < len(c) and k < len(toks) and c.startswith(j):
            j, k = j + toks[k], k + 1
        if j == c or j == c + "s":
            return 1.0
        if not whole and j.startswith(c) and not (c[-1].isdigit() and j[len(c)].isdigit()):
            best = 0.8
    if best or whole or not inside:
        return best
    if c.isdigit():
        return 0.5 if len(c) > 1 and any(re.search(r"(?<!\d)" + c + r"(?!\d)", t) for t in toks) else 0.0
    return 0.5 if len(c) >= 4 and any(c in t for t in toks) else 0.0


def _match(u, text, inside=True):
    best = max(_word(c, text, u["exact"], inside) for c in u["own"])
    if best < 0.75 and u["syn"] and any(_word(c, text, True) for c in u["syn"]):
        best = 0.75
    if not best and u["words"]:
        best = 0.9 * min(_match(w, text, inside) for w in u["words"])
    return best


def _best(clause, text):
    return max(_match(u, text) for u in clause)


def matches(text, q):
    """True when `text` satisfies every part of the query. An empty query matches everything."""
    clauses, neg = parse(q or "")
    t = _text(text)
    return all(_best(c, t) for c in clauses) and not any(_match(u, t, inside=False) for u in neg)


def score(q, title, rest=""):
    """(relevance 0-1, share of the query's parts found, tier). Words found only in `rest` (seller, marketplace) count for
    less than words in the title. Tiers, so that price can decide between equally good matches and a cheap near-miss never
    beats the real item: 2 = every part is a word of the title, 1 = every part found but one only inside a word or in
    `rest`, 0 = something is missing, -1 = contains an excluded word."""
    clauses, neg = parse(q or "")
    t, full = _text(title), _text(f"{title} {rest}")
    if any(_match(u, full, inside=False) for u in neg):
        return 0.0, 0.0, -1
    if not clauses:
        return 0.0, 1.0, 2
    got = [_best(c, t) or 0.4 * _best(c, full) for c in clauses]
    return round(sum(got) / len(got), 4), sum(1 for g in got if g) / len(got), 2 if min(got) >= 0.7 else 1 if min(got) else 0


# ---------------------------------------------------------------- typo fixing
def distance(a, b, limit):
    """Edits between two words (a swap of neighbours counts once); limit + 1 when further apart than `limit`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            v = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                v = min(v, prev2[j - 2] + 1)
            cur.append(v)
        if min(cur) > limit:
            return limit + 1
        prev2, prev = prev, cur
    return min(prev[-1], limit + 1)


def correct(q, texts=()):
    """The query with misspelt words fixed, or None when nothing needed fixing. Only plain words of 4+ letters are touched,
    and only when they are not a known word and match none of `texts` (so a real brand we don't know is never rewritten
    while listings mention it)."""
    todo = [i for i in _items(q) if not i["exact"] and not i["neg"] and len(i["text"]) >= 4 and i["text"].isascii()
            and i["text"].isalpha() and not any(v.startswith(singular(i["text"])) for v in VOCAB)]
    if not todo:
        return None
    parsed = [_text(t) for t in texts]
    seen, fixed = {w for t in parsed for w in t[0] if len(w) >= 4 and w.isascii() and w.isalpha()}, {}
    for it in todo:
        w = it["text"]
        if any(_match(_unit([w]), t) for t in parsed):
            continue
        limit = 2 if len(w) >= 8 else 1
        best = min(((distance(w, v, limit), v not in seen, v) for v in seen | set(VOCAB)
                    if v[0] == w[0] or v[:2] == w[1::-1]), default=None)
        if best and best[0] <= limit:
            fixed[it["raw"]] = best[2]
    if not fixed:
        return None
    return re.sub(r"[^\s|]+", lambda m: fixed.get(m.group(0), m.group(0)), q)


def js_config():
    return {"syn": SYN, "vocab": VOCAB, "stop": sorted(STOP), "whole": sorted(WHOLE), "mask": MASK, "max": _MAXLEN}
