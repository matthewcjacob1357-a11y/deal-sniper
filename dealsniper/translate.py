"""Automatic English translation of Japanese / Korean (and other non-Latin) listing titles. $0, tiny RAM.

* Provider: Google's free web endpoints (translate.googleapis.com `client=gtx`, then clients5 `dict-chrome-ex`), no key,
  no local model. Titles are batched (<= BATCH per request, newline separated, one request per source language).
* Cache: bounded in-memory LRU (2,000) in front of a persistent `translations` table (Postgres / SQLite).
* Never blocks or crashes: a hard deadline per call, a polite pace between requests, a cool-down after a 429, and a built-in
  brand / garment / colour / condition glossary as the last resort (glossary results are shown but never cached, so the
  real translation replaces them as soon as the endpoint answers).
* Condition labels (新品・未使用, 未使用に近い, 새상품 ...) are translated by dictionary alone: instant, no network."""
import collections, json, logging, os, re, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request

log = logging.getLogger("dealsniper.translate")

REMOTE = os.environ.get("DS_TRANSLATE_REMOTE", "1") != "0"   # kill-switch / tests: no network, no glossary, cache lookups only
BATCH = int(os.environ.get("DS_TRANSLATE_BATCH", "20"))
MAX_REQ_CHARS = 3500          # per request body
MAX_SRC = 400                 # longer titles are cut for the cache key / request
MIN_GAP = float(os.environ.get("DS_TRANSLATE_GAP", "1.2"))   # polite pause between remote requests (seconds)
COOLDOWN = float(os.environ.get("DS_TRANSLATE_COOLDOWN", "90"))   # skip the remote this long after a 429 / hard failure
LRU_MAX = 2000
UA = "Mozilla/5.0 (compatible; DealSniper/1.0)"

# ---------------------------------------------------------------- script detection
_HANGUL = re.compile(r"[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]")
_KANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_OTHER = re.compile(r"[\u0400-\u052f\u0590-\u06ff\u0750-\u077f\u0e00-\u0e7f]")   # Cyrillic, Hebrew, Arabic, Thai
_NON_LATIN = re.compile("|".join(x.pattern for x in (_HANGUL, _KANA, _HAN, _OTHER)))


def needs_translation(text):
    """True when `text` has Hangul, Kana, Han ideographs or another non-Latin script. English / Latin titles: False."""
    return isinstance(text, str) and bool(_NON_LATIN.search(text))


def source_lang(text):
    """'ko' | 'ja' | 'auto' for the translate endpoint (explicit codes avoid ja/ko mix-ups inside one batch)."""
    if _HANGUL.search(text):
        return "ko"
    if _KANA.search(text):
        return "ja"
    return "auto"


# ---------------------------------------------------------------- glossary (fallback + pre-substitution)
BRANDS = {
    "メゾンマルジェラ": "Maison Margiela", "メゾン マルジェラ": "Maison Margiela", "マルタンマルジェラ": "Martin Margiela",
    "マルジェラ": "Margiela", "メゾンマルタンマルジェラ": "Maison Martin Margiela",
    "リックオウエンス": "Rick Owens", "リック・オウエンス": "Rick Owens", "リックオウエンスダークシャドウ": "Rick Owens DRKSHDW",
    "リックオウエンスダークシャドウ": "Rick Owens DRKSHDW", "ダークシャドウ": "DRKSHDW", "ラモーンズ": "Ramones",
    "アークテリクス": "Arc'teryx", "アークテリックス": "Arc'teryx", "アークテリクス": "Arc'teryx",
    "ストーンアイランド": "Stone Island", "ステューシー": "Stussy", "ステューシ": "Stussy", "シュプリーム": "Supreme",
    "ボッテガヴェネタ": "Bottega Veneta", "ボッテガ・ヴェネタ": "Bottega Veneta", "ボッテガ": "Bottega Veneta",
    "プラダ": "Prada", "アクネストゥディオズ": "Acne Studios", "アクネ ストゥディオズ": "Acne Studios",
    "ヨウジヤマモト": "Yohji Yamamoto", "ヨージヤマモト": "Yohji Yamamoto", "ミハラヤスヒロ": "Mihara Yasuhiro",
    "メゾンミハラヤスヒロ": "Maison Mihara Yasuhiro", "コムデギャルソン": "Comme des Garcons", "ギャルソン": "Garcons",
    "イッセイミヤケ": "Issey Miyake", "ヴィヴィアンウエストウッド": "Vivienne Westwood", "ナイキ": "Nike",
    "アディダス": "Adidas", "ノースフェイス": "The North Face", "パタゴニア": "Patagonia", "ルイヴィトン": "Louis Vuitton",
    "グッチ": "Gucci", "バレンシアガ": "Balenciaga", "サンローラン": "Saint Laurent", "セリーヌ": "Celine",
    "ジルサンダー": "Jil Sander", "ラフシモンズ": "Raf Simons", "カルバンクライン": "Calvin Klein",
    "ニューバランス": "New Balance", "コンバース": "Converse", "ドクターマーチン": "Dr. Martens", "チャンピオン": "Champion",
    "ラルフローレン": "Ralph Lauren", "バーバリー": "Burberry", "モンクレール": "Moncler", "カナダグース": "Canada Goose",
    "メゾン マルジェラ": "Maison Margiela",
    # Korean
    "메종 마르지엘라": "Maison Margiela", "메종마르지엘라": "Maison Margiela", "마르지엘라": "Margiela",
    "릭오웬스": "Rick Owens", "릭 오웬스": "Rick Owens", "아크테릭스": "Arc'teryx", "아크테릭": "Arc'teryx",
    "스톤아일랜드": "Stone Island", "스톤 아일랜드": "Stone Island", "스투시": "Stussy", "슈프림": "Supreme",
    "보테가베네타": "Bottega Veneta", "보테가 베네타": "Bottega Veneta", "프라다": "Prada", "아크네스튜디오": "Acne Studios",
    "아크네 스튜디오": "Acne Studios", "요지야마모토": "Yohji Yamamoto", "요지 야마모토": "Yohji Yamamoto",
    "미하라야스히로": "Mihara Yasuhiro", "꼼데가르송": "Comme des Garcons", "이세이미야케": "Issey Miyake",
    "나이키": "Nike", "아디다스": "Adidas", "노스페이스": "The North Face", "파타고니아": "Patagonia", "구찌": "Gucci",
    "발렌시아가": "Balenciaga", "생로랑": "Saint Laurent", "몽클레어": "Moncler", "뉴발란스": "New Balance",
}
WORDS = {
    # garments (JP)
    "ジャーマントレーナー": "German Trainer", "ジャーマン トレーナー": "German Trainer", "ジャケット": "jacket", "ブルゾン": "blouson",
    "コート": "coat", "トレンチ": "trench", "ダウン": "down", "パーカー": "hoodie", "フーディ": "hoodie", "スウェット": "sweatshirt",
    "トレーナー": "sweatshirt", "Tシャツ": "T-shirt", "ティーシャツ": "T-shirt", "カットソー": "top", "シャツ": "shirt",
    "ニット": "knit", "セーター": "sweater", "カーディガン": "cardigan", "ベスト": "vest", "パンツ": "pants", "デニム": "denim",
    "ジーンズ": "jeans", "スラックス": "slacks", "ショーツ": "shorts", "スカート": "skirt", "ワンピース": "dress",
    "スニーカー": "sneakers", "ローカット": "low-cut", "ハイカット": "high-top", "ブーツ": "boots", "サンダル": "sandals",
    "ローファー": "loafers", "シューズ": "shoes", "靴": "shoes", "バッグ": "bag", "リュック": "backpack", "財布": "wallet",
    "マウンテンパーカー": "mountain parka", "マウンテンジャケット": "mountain jacket", "ワッペン": "patch", "ライダース": "riders jacket",
    "レザー": "leather", "牛革": "cowhide", "本革": "genuine leather", "ナイロン": "nylon", "コットン": "cotton", "ウール": "wool",
    "ゴアテックス": "Gore-Tex", "ミュール": "mules", "アメリカズカップ": "America's Cup", "ダメージ": "damaged", "スケルトン": "skeleton",
    "メンズ": "men's", "レディース": "women's", "ユニセックス": "unisex", "キッズ": "kids",
    # colours (JP)
    "ブラック": "black", "ホワイト": "white", "ブルー": "blue", "ネイビー": "navy", "レッド": "red", "グリーン": "green",
    "カーキ": "khaki", "ベージュ": "beige", "ブラウン": "brown", "グレー": "gray", "ピンク": "pink", "イエロー": "yellow",
    "オレンジ": "orange", "パープル": "purple", "シルバー": "silver", "ゴールド": "gold", "オリーブ": "olive", "黒": "black",
    "白": "white", "紺": "navy", "赤": "red", "青": "blue", "緑": "green", "茶": "brown", "灰色": "gray",
    # sale wording (JP)
    "新品": "new", "未使用": "unused", "美品": "good condition", "極美品": "mint condition", "中古": "used", "送料無料": "free shipping",
    "正規品": "authentic", "国内正規": "domestic authentic", "最終値下げ": "final price drop", "値下げ": "price drop", "即決": "buy it now",
    "定価": "retail price", "限定": "limited", "希少": "rare", "初期": "early", "古着": "vintage", "サイズ": "size", "約": "approx.",
    "程度": "grade", "カラー": "color", "ヨゴレ": "stains", "汚れ": "stains", "傷": "scratches", "あり": "", "なし": "none",
    "ホワイト": "white", "人気": "popular", "完売": "sold out", "タグ付き": "with tags", "箱付き": "with box", "付属品": "accessories",
    # Korean
    "자켓": "jacket", "재킷": "jacket", "점퍼": "jumper", "코트": "coat", "패딩": "puffer", "후드": "hoodie", "후디": "hoodie",
    "맨투맨": "sweatshirt", "티셔츠": "T-shirt", "셔츠": "shirt", "니트": "knit", "가디건": "cardigan", "조끼": "vest",
    "바지": "pants", "청바지": "jeans", "데님": "denim", "반바지": "shorts", "스커트": "skirt", "원피스": "dress",
    "스니커즈": "sneakers", "운동화": "sneakers", "부츠": "boots", "샌들": "sandals", "로퍼": "loafers", "신발": "shoes",
    "가방": "bag", "백팩": "backpack", "지갑": "wallet", "가죽": "leather", "레더": "leather", "나일론": "nylon", "면": "cotton",
    "울": "wool", "고어텍스": "Gore-Tex", "독일군": "German army trainer", "레플리카": "replica", "아메리카스컵": "America's Cup",
    "블랙": "black", "화이트": "white", "블루": "blue", "네이비": "navy", "레드": "red", "그린": "green", "카키": "khaki",
    "베이지": "beige", "브라운": "brown", "그레이": "gray", "핑크": "pink", "검정": "black", "흰색": "white",
    "새상품": "brand new", "새제품": "brand new", "미개봉": "unopened", "미착용": "unworn", "정품": "authentic", "급처": "quick sale",
    "택포": "shipping included", "무배": "free shipping", "한정판": "limited edition", "사이즈": "size", "남성": "men's",
    "여성": "women's", "남녀공용": "unisex", "상태좋음": "good condition", "풀박스": "full box",
}
GLOSSARY = {**WORDS, **BRANDS}
_G_RX = re.compile("|".join(re.escape(k) for k in sorted(GLOSSARY, key=len, reverse=True)))
_PRE = {**BRANDS, "ジャーマントレーナー": "German Trainer", "ジャーマン トレーナー": "German Trainer"}
_PRE_RX = re.compile("|".join(re.escape(k) for k in sorted(_PRE, key=len, reverse=True)))

# listing condition labels (Rakuma / Mercari / Yahoo JP / Bunjang wording) -> the app's English condition labels
CONDITIONS = {
    "新品、未使用": "New", "新品・未使用": "New", "新品未使用": "New", "新品": "New", "未使用": "New", "未開封": "New",
    "未使用に近い": "Like new", "ほぼ新品": "Like new", "極美品": "Like new", "美品": "Like new",
    "目立った傷や汚れなし": "Good", "目立った傷や汚れ無し": "Good", "傷や汚れなし": "Good", "良好": "Good",
    "やや傷や汚れあり": "Fair", "やや傷あり": "Fair", "傷や汚れあり": "Worn", "使用感あり": "Worn",
    "全体的に状態が悪い": "Poor", "状態が悪い": "Poor", "ジャンク": "Poor", "中古": "Used",
    "새상품": "New", "새 상품": "New", "새제품": "New", "미개봉": "New", "미사용": "New", "미착용": "New",
    "거의 새것": "Like new", "거의 새 상품": "Like new", "사용감 적음": "Like new", "사용감 거의 없음": "Like new",
    "상태 좋음": "Good", "상태좋음": "Good", "깨끗함": "Good", "사용감 있음": "Fair", "사용감 많음": "Worn",
    "하자 있음": "Worn", "고장": "Poor", "파손": "Poor", "중고": "Used", "중고상품": "Used",
}
_COND_RX = re.compile("|".join(re.escape(k) for k in sorted(CONDITIONS, key=len, reverse=True)))


def translate_condition(text, default=None):
    """'新品・未使用' -> 'New', '傷や汚れあり' -> 'Worn', '새상품' -> 'New'. English / empty text is returned unchanged;
    non-English text with no dictionary hit returns `default`. Never touches the network."""
    if not text or not needs_translation(text):
        return text
    t = re.sub(r"[\s\u3000]+", "", unicodedata.normalize("NFKC", str(text)))
    if t in CONDITIONS or text.strip() in CONDITIONS:
        return CONDITIONS.get(t) or CONDITIONS[text.strip()]
    m = _COND_RX.search(t)
    return CONDITIONS[m.group(0)] if m else default


# ---------------------------------------------------------------- cleanup
_PUNCT_BEFORE = re.compile(r"\s+([,.;:!?%)\]}])")
_PUNCT_AFTER = re.compile(r"([(\[{])\s+")
_DUP_WORD = re.compile(r"\b([A-Za-z][A-Za-z'’]{2,})(?:\s+\1\b)+", re.I)
_DUP_BIGRAM = re.compile(r"\b([A-Za-z][A-Za-z'’]+ [A-Za-z][A-Za-z'’]+)(?:\s+\1\b)+", re.I)


_DUP_PAREN = re.compile(r"(\b[A-Za-z][A-Za-z'’.&\- ]{2,40}?)\s*\(\s*\1\s*\)", re.I)


def clean_text(s):
    """Tidy translator output: full-width -> ASCII, odd spacing around brackets/punctuation, 'Margiela Margiela' repeats.
    Numbers, sizes and codes (S39WS0097, 26.5, 23cm) are left alone."""
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"[\s\u3000]+", " ", s).strip()
    s = _PUNCT_BEFORE.sub(r"\1", s)
    s = _PUNCT_AFTER.sub(r"\1", s)
    s = re.sub(r"(?<=[A-Za-z])(?=[◆★☆■□●○▲△▼▽◇♦♪※])|(?<=[◆★☆■□●○▲△▼▽◇♦♪※])(?=[A-Za-z])", " ", s)
    s = _DUP_PAREN.sub(r"\1 ", s)
    for _ in range(2):
        s = _DUP_BIGRAM.sub(r"\1", s)
        s = _DUP_WORD.sub(r"\1", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip(" /|,;-")


def glossary_translate(text):
    """Dictionary-only translation (the fallback). Returns '' when nothing in the dictionary matched."""
    if not text:
        return ""
    hit = []
    def rep(m):
        hit.append(1)
        return f" {GLOSSARY[m.group(0)]} "
    out = _G_RX.sub(rep, unicodedata.normalize("NFKC", str(text)))
    return clean_text(out) if hit else ""


def _pre(text):
    """Pin brand names to their English spelling before the remote sees the title (keeps 'Maison Margiela' stable)."""
    return _PRE_RX.sub(lambda m: f" {_PRE[m.group(0)]} ", text)


# ---------------------------------------------------------------- caches
class Translations(dict):
    """{src: en}. `.fallback` = the sources that only got a glossary result (never cached)."""
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fallback = set()
        self.remote = 0       # remote requests spent


class _LRU:
    def __init__(self, n):
        self.n, self.d, self.lock = n, collections.OrderedDict(), threading.Lock()

    def get(self, k):
        with self.lock:
            v = self.d.get(k)
            if v is not None:
                self.d.move_to_end(k)
            return v

    def put(self, k, v):
        with self.lock:
            self.d[k] = v
            self.d.move_to_end(k)
            while len(self.d) > self.n:
                self.d.popitem(last=False)

    def clear(self):
        with self.lock:
            self.d.clear()

    def __len__(self):
        return len(self.d)


MEM = _LRU(LRU_MAX)


def _key(t):
    return re.sub(r"[\s\u3000]+", " ", str(t)).strip()[:MAX_SRC]


def _dbmod(db):
    if db is False:
        return None
    if db is None:
        from . import db as _db
        return _db
    return db


def _db_get(db, keys):
    out = {}
    if db is None or not keys:
        return out
    try:
        for i in range(0, len(keys), 150):
            part = keys[i:i + 150]
            with db.conn() as c:
                for r in c.execute(f"SELECT src, en FROM translations WHERE src IN ({','.join('?' * len(part))})", part).fetchall():
                    out[r["src"]] = r["en"]
    except Exception as e:   # a DB hiccup must never break a page
        log.warning("translation cache read failed: %s", e)
    return out


def _db_put(db, pairs):
    if db is None or not pairs:
        return
    now = time.time()
    try:
        with db.conn() as c:
            for s, e in pairs:
                c.execute("INSERT INTO translations(src, en, updated_at) VALUES(?,?,?) "
                          "ON CONFLICT(src) DO UPDATE SET en=excluded.en, updated_at=excluded.updated_at", (s, e, now))
    except Exception as e:
        log.warning("translation cache write failed: %s", e)


# ---------------------------------------------------------------- remote
# Several free providers, tried in order; each one has its own health + cool-down, so a provider that rate-limits this
# server's IP (Render's shared egress gets 429s from Google at times) just drops out for a while and the next one answers.
_prov = {}
_rlock = threading.Lock()
_state = {"last": 0.0}


class _Remote(Exception):
    pass


class _Quota(Exception):
    """Provider says its free quota is used up (cool down for a long time)."""


def _pname(fn):
    return getattr(fn, "__name__", type(fn).__name__)


def _pst(fn):
    return _prov.setdefault(_pname(fn), {"ok": 0, "fail": 0, "fails": 0, "last": "", "cool_until": 0.0})


def cooling():
    """True when every provider is cooling down (the remote is skipped entirely: pages never wait on it)."""
    now = time.time()
    return not ENDPOINTS or all(now < _pst(f)["cool_until"] for f in ENDPOINTS)


def reset():
    """Forget memory cache + provider health (tests)."""
    MEM.clear()
    _prov.clear()
    _state.update(last=0.0)


def provider_status():
    now = time.time()
    return {n: {"ok": v["ok"], "fail": v["fail"], "last": v["last"], "cool_s": max(0, int(v["cool_until"] - now))}
            for n, v in _prov.items()}


def _http(url, data, timeout, headers=None):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded",
                                                          **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def gtx(texts, sl, timeout):
    """translate.googleapis.com (client=gtx): one POST, titles newline-separated."""
    body = urllib.parse.urlencode({"client": "gtx", "sl": sl, "tl": "en", "dt": "t", "q": "\n".join(texts)}).encode()
    j = json.loads(_http("https://translate.googleapis.com/translate_a/single", body, timeout))
    return "".join((p[0] or "") for p in j[0] if p).split("\n")


def gtx_web(texts, sl, timeout):
    """Same API on translate.google.com (a separate host / rate bucket)."""
    body = urllib.parse.urlencode({"client": "gtx", "sl": sl, "tl": "en", "dt": "t", "ie": "UTF-8", "oe": "UTF-8", "q": "\n".join(texts)}).encode()
    j = json.loads(_http("https://translate.google.com/translate_a/single", body, timeout))
    return "".join((p[0] or "") for p in j[0] if p).split("\n")


def dict_chrome(texts, sl, timeout):
    """clients5.google.com (Chrome's dictionary extension endpoint): multiple q= in one POST."""
    body = urllib.parse.urlencode([("client", "dict-chrome-ex"), ("sl", sl), ("tl", "en")] + [("q", t) for t in texts]).encode()
    j = json.loads(_http("https://clients5.google.com/translate_a/t", body, timeout))
    if isinstance(j, list) and j and isinstance(j[0], list):   # sl=auto answers [[text, lang], ...]
        j = [x[0] for x in j]
    if isinstance(j, str):
        j = [j]
    return [str(x) for x in j]


MOZHI_HOSTS = tuple(h for h in os.environ.get("DS_MOZHI_HOSTS", "mozhi.pussthecat.org").split(",") if h)


def mozhi(texts, sl, timeout):
    """A public Mozhi instance (open-source Google-Translate front end, no key). GET, so sub-batches of <= 8 titles."""
    out, t_end = [], time.time() + timeout
    for i in range(0, len(texts), 8):
        part = texts[i:i + 8]
        last = None
        for host in MOZHI_HOSTS:
            url = f"https://{host}/api/translate?" + urllib.parse.urlencode({"engine": "google", "from": sl, "to": "en", "text": "\n".join(part)})
            try:
                j = json.loads(_http(url, None, max(1.5, t_end - time.time()), {"Content-Type": "application/json"}))
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    raise
                last = e
                continue
            res = [x.strip() for x in str(j.get("translated-text") or "").split("\n")]
            if len(res) == len(part):
                out += res
                break
            last = _Remote("mozhi: count mismatch")
        else:
            raise last or _Remote("mozhi: no host")
    return out


def mymemory(texts, sl, timeout, deadline=None):
    """api.mymemory.translated.net (anonymous: ~5,000 chars/day per IP, 500 bytes per query): one request per title.
    Returns None for titles it could not do (out of time / low-confidence match)."""
    out, t_end = [], time.time() + timeout
    for t in texts:
        if time.time() > t_end - 1.0:
            out.append(None)
            continue
        q = t[:140]
        url = "https://api.mymemory.translated.net/get?" + urllib.parse.urlencode({"q": q, "langpair": f"{sl if sl != 'auto' else 'ja'}|en"})
        j = json.loads(_http(url, None, max(1.0, t_end - time.time()), {"Content-Type": "application/json"}))
        txt = (j.get("responseData") or {}).get("translatedText") or ""
        if j.get("quotaFinished") or "MYMEMORY WARNING" in txt.upper() or str(j.get("responseStatus")) == "429":
            raise _Quota("mymemory daily quota used")
        match = (j.get("responseData") or {}).get("match")
        ok = str(j.get("responseStatus")) == "200" and txt and (match is None or float(match) >= 0.5)
        out.append(unescape_html(txt) if ok else None)
        time.sleep(0.25)
    return out


def unescape_html(s):
    import html
    return html.unescape(s)


ENDPOINTS = (gtx, gtx_web, dict_chrome, mozhi, mymemory)


def _fail(fn, why, cool):
    st = _pst(fn)
    st["fail"] += 1
    st["fails"] += 1
    st["last"] = why
    if cool:
        st["cool_until"] = time.time() + cool * min(4, st["fails"])
        log.warning("translate: %s -> %s, cooling down %ss", _pname(fn), why, int(st["cool_until"] - time.time()))


def _call(texts, sl, deadline):
    """One batched request (with pacing) via the first healthy provider; list of len(texts) (None = not translated).
    Raises _Remote when no provider could answer."""
    if not REMOTE or cooling():
        raise _Remote("remote disabled / cooling down")
    wait_s = _state["last"] + MIN_GAP - time.time()
    if wait_s > 0:
        if time.time() + wait_s >= deadline:
            raise _Remote("no time left")
        time.sleep(wait_s)
    last_err = None
    for fn in ENDPOINTS:
        st = _pst(fn)
        left = deadline - time.time()
        if left < 0.4:
            break
        if time.time() < st["cool_until"]:
            continue
        with _rlock:
            _state["last"] = time.time()
        try:
            out = fn(texts, sl, min(left, 8))
        except urllib.error.HTTPError as e:   # Google's 429 arrives as a 302 to the 'sorry' page, then 429
            try:
                body = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", e.read(600).decode("utf-8", "replace")))[:140]
            except Exception:
                body = ""
            _fail(fn, f"HTTP {e.code} {e.headers.get('Retry-After', '') if e.headers else ''} {body}".strip(), COOLDOWN if e.code in (429, 403, 503) else 0)
            last_err = e
            continue
        except _Quota as e:
            _fail(fn, "quota", 3600)
            last_err = e
            continue
        except Exception as e:   # timeout, DNS, bad JSON ...
            _fail(fn, type(e).__name__, 0)
            last_err = e
            continue
        if len(out) != len(texts):
            _fail(fn, f"count {len(out)}!={len(texts)}", 0)
            last_err = _Remote(f"{_pname(fn)}: got {len(out)} for {len(texts)}")
            continue
        if not any(out):
            _fail(fn, "empty", 0)
            last_err = _Remote(f"{_pname(fn)}: empty")
            continue
        st["ok"] += 1
        st["fails"] = 0
        st["last"] = "ok"
        return out
    raise last_err if isinstance(last_err, _Remote) else _Remote(str(last_err))


def _remote_group(items, sl, deadline, res):
    """items: [(src, text)] -> fills res[src]. A count mismatch splits the batch in halves; an outage raises nothing."""
    if not items:
        return
    try:
        out = _call([t for _, t in items], sl, deadline)
        res.remote += 1
    except _Remote as e:
        if "got" in str(e) and len(items) > 1:    # separator confusion: halve and retry
            mid = len(items) // 2
            _remote_group(items[:mid], sl, deadline, res)
            _remote_group(items[mid:], sl, deadline, res)
        return
    for (src, _), en in zip(items, out):
        if en:
            res[src] = en


# ---------------------------------------------------------------- public API
def translate_batch(texts, db=None, timeout=6, remote=True):
    """{src: english} for every NON-English string in `texts` (English strings are skipped without any lookup).
    Order: memory LRU -> DB cache -> one batched request per source language (<= BATCH titles / request).
    Entries in `.fallback` only have a glossary result (shown, not cached). Never raises."""
    res = Translations()
    try:
        todo, seen = [], set()
        for t in texts or []:
            if isinstance(t, str) and t not in seen and needs_translation(t):
                seen.add(t)
                todo.append(t)
        if not todo:
            return res
        keys = {t: _key(t) for t in todo}
        miss = []
        for t in todo:
            v = MEM.get(keys[t])
            if v:
                res[t] = v
            else:
                miss.append(t)
        d = _dbmod(db)
        if miss:
            got = _db_get(d, list({keys[t] for t in miss}))
            still = []
            for t in miss:
                v = got.get(keys[t])
                if v:
                    MEM.put(keys[t], v)
                    res[t] = v
                else:
                    still.append(t)
            miss = still
        if miss and remote and REMOTE and not cooling():
            deadline = time.time() + max(0.5, timeout)
            fresh = Translations()
            groups = {}
            for t in miss:
                groups.setdefault(source_lang(t), []).append(t)
            for sl, items in groups.items():
                batch, size = [], 0
                for t in items:
                    cl = keys[t].replace("\n", " ")
                    if batch and (len(batch) >= BATCH or size + len(cl) > MAX_REQ_CHARS):
                        _remote_group(batch, sl, deadline, fresh)
                        batch, size = [], 0
                    batch.append((t, _pre(cl)))
                    size += len(cl)
                _remote_group(batch, sl, deadline, fresh)
            res.remote = fresh.remote
            store = []
            for t in miss:
                en = clean_text(fresh.get(t, ""))
                if en and en != keys[t]:
                    res[t] = en
                    MEM.put(keys[t], en)
                    store.append((keys[t], en))
            _db_put(d, store)
        for t in todo:   # whatever is still missing: glossary (not cached). DS_TRANSLATE_REMOTE=0 = feature off (cache only)
            if t not in res and REMOTE:
                g = glossary_translate(t)
                if g:
                    res[t] = g
                    res.fallback.add(t)
    except Exception:
        log.exception("translate_batch failed (returning what we have)")
    return res


def annotate(rows, db=None, timeout=4, key="title", remote=True):
    """Set row['title_en'] on dict rows (translation, or the title itself when it is already English) in ONE batch.
    Rows that already carry a non-empty title_en are left alone. Returns the Translations used."""
    todo = [r for r in rows if not r.get("title_en") and needs_translation(r.get(key))]
    tr = translate_batch([r[key] for r in todo], db=db, timeout=timeout, remote=remote)
    for r in rows:
        if r.get("title_en"):
            continue
        t = r.get(key) or ""
        r["title_en"] = t if not needs_translation(t) else tr.get(t, "")
    return tr


def display_title(row, on=True):
    """What to show as the listing title: the English one when auto-translate is on and one exists."""
    t = row.get("title") or ""
    en = row.get("title_en") or ""
    return en if on and en else t


def is_translated(row):
    en, t = row.get("title_en") or "", row.get("title") or ""
    return bool(en) and en != t and needs_translation(t)


# ---------------------------------------------------------------- background backfill of stored listings
_bf = {"done": 0, "steps": 0, "running": False, "last": 0.0, "last_n": 0, "last_foreign": 0, "last_english": 0, "last_remote": 0, "error": "", "stage": "not started"}
_bf_skip = {}


def backfill_step(db=None, limit=20, timeout=8):
    """Translate up to `limit` distinct untranslated non-English titles in `listings` (and mark English titles, in bulk).
    Returns (translated, pending_non_english). translated == 0 with pending > 0 means the remote is unavailable."""
    d = _dbmod(db)
    _bf["steps"] += 1
    with d.conn() as c:
        rows = c.execute("SELECT DISTINCT title FROM listings WHERE title_en IS NULL OR title_en='' LIMIT 600").fetchall()
        titles = [r["title"] for r in rows if r["title"]]
    foreign = [t for t in titles if needs_translation(t) and _bf_skip.get(t, 0) < 3]
    english = [t for t in titles if not needs_translation(t)]
    n = 0
    if foreign:                                    # the visible win first
        batch = foreign[:limit]
        tr = translate_batch(batch, db=d, timeout=timeout)
        with d.conn() as c:
            for t in batch:
                en = tr.get(t)
                if en and t not in tr.fallback:
                    c.execute("UPDATE listings SET title_en=? WHERE title=? AND (title_en IS NULL OR title_en='')", (en, t))
                    n += 1
                else:
                    _bf_skip[t] = _bf_skip.get(t, 0) + (1 if tr.remote else 0)
        _bf["last_remote"] = tr.remote
    if english:                                    # English rows just need title_en = title (a few statements, not one per title)
        with d.conn() as c:
            for i in range(0, len(english), 100):
                part = english[i:i + 100]
                c.execute(f"UPDATE listings SET title_en=title WHERE (title_en IS NULL OR title_en='') AND title IN ({','.join('?' * len(part))})", part)
    _bf["done"] += n
    _bf["last_n"], _bf["last_foreign"], _bf["last_english"] = n, len(foreign), len(english)
    return n, len(foreign) - n


def backfill_loop(db=None, should_pause=lambda: False, sleep=time.sleep, start_delay=10, pause=2.5, idle=900):
    """Daemon-thread body: batches of 20 every couple of seconds, standing down for live searches, backing off on outages."""
    _bf["stage"] = "starting"
    sleep(start_delay)
    _bf["running"] = True
    while True:
        try:
            _bf["stage"] = "paused"
            while should_pause():
                sleep(2)
            _bf["stage"] = "step"
            n, pending = backfill_step(db)
            _bf["last"] = time.time()
            if pending == 0 and n == 0:
                _bf["stage"] = "idle"
                sleep(pause if _bf["last_english"] else idle)    # more English rows to mark? keep going; else idle
            elif n == 0:
                _bf["stage"] = "backoff"
                sleep(60 if cooling() else 20)       # remote unavailable: try again later
            else:
                _bf["stage"] = "pacing"
                sleep(pause)
        except Exception as e:
            _bf["error"] = f"{type(e).__name__}: {e}"[:200]
            log.warning("translation backfill error: %s", e)
            sleep(60)


def stats(db=None):
    d = _dbmod(db)
    out = {"remote": REMOTE, "cooling": cooling(), "providers": provider_status(), "mem_cache": len(MEM),
           "backfill": {k: _bf[k] for k in ("stage", "done", "steps", "last_n", "last_foreign", "last_english", "last_remote", "error")}}
    try:
        with d.conn() as c:
            out["translated"] = c.execute("SELECT COUNT(*) AS n FROM listings WHERE title_en<>'' AND title_en<>title").fetchone()["n"]
            out["pending"] = c.execute("SELECT COUNT(*) AS n FROM listings WHERE title_en IS NULL OR title_en=''").fetchone()["n"]
            out["cached"] = c.execute("SELECT COUNT(*) AS n FROM translations").fetchone()["n"]
    except Exception:
        pass
    return out
