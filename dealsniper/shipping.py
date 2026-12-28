"""Shipping-cost predictor: what it costs to get a listing to the visitor's door.

Pure data + arithmetic (no network, no models, a few KB of RAM). Three steps:

1. Estimate the parcel: garment type from the title (EN / JP / KR keywords, the same
   category vocabulary as taxonomy.py) -> typical packed weight (g) and box size (cm).
2. Price the route the item actually takes from its marketplace:
     * Yahoo! Auctions JP / Rakuma -> Buyee (the official Yahoo partner proxy) -> Japan Post EMS.
       Buyee: JPY 500 service fee per order (since 2026-04-01), Lite plan JPY 0, free consolidation.
       EMS is charged on actual weight, rounded up to Japan Post's weight steps; the 2026 table is
       used until 2027-01-31 and the announced 2027-02-01 table after that.
     * Bunjang Global -> one of its Korean warehouse partners (Delivered Korea / Paysable / Kfriday)
       -> Korea Post K-Packet (<= 2 kg) or EMS. Charged on max(actual, L*W*H/6000).
     * VSP Consignment (Canada) ships itself: flat cross-border rates.
     * Kindal / TreFac Style (Japan) are priced on the same proxy + EMS route as Yahoo! Auctions JP.
     * Marrkt (UK) ships itself: flat DHL rates, and it covers US taxes and tariffs.
     * US marketplaces: their own domestic shipping (already on the listing); not estimated abroad.
3. Import charges for the destination country: duty and VAT/GST/sales tax with the local
   thresholds, plus the carrier's customs-handling fee.

Sources (checked 2026-12-12), see research/SHIPPING.md for the full notes:
  Japan Post EMS zone 4 table (post.japanpost.jp/int/charge/list/ems4_en.html), zone 1-5 anchors
  (jeprajp.com 2026-10-09), 2027-02-01 revision (leap.site 2026-12-08), Buyee fees
  (furima-hunter.com 2026-11-13, japanproxy.kakuni-lab.com 2026-10-06), Korea Post K-Packet table
  (kpds.koreapost.go.kr 4410) and EMS 2026-07-01 goods rates (seoulwindow.com 2026-10-16),
  Bunjang Global shipping/customs guides (globalbunjang.com 2026-10-23), US duty on JP/KR apparel
  12% MFN + 0.5% S301 (calcmytariff.com 2026-12), EU EUR 3 per-item duty from 2026-07-01
  (trade.ec.europa.eu)."""
import datetime
import re
from functools import lru_cache

from . import taxonomy

# ---------------------------------------------------------------- 1. parcel estimate
# category -> (garment weight g, group). Groups carry the packed box size and packaging weight.
WEIGHTS = {
    "hoodie": 650, "zip hoodie": 700, "sweatshirt": 550, "t-shirt": 200, "long sleeve tee": 250,
    "button-up shirt": 280, "flannel shirt": 400, "polo shirt": 250, "knit sweater": 550, "cardigan": 550,
    "turtleneck": 450, "jersey": 250, "tank top": 150,
    "jacket": 1000, "puffer jacket": 1100, "down parka": 1600, "trench coat": 1300, "overcoat": 1600,
    "leather jacket": 1800, "bomber jacket": 1000, "denim jacket": 1000, "varsity jacket": 1400,
    "shell jacket": 500, "fleece jacket": 600, "work jacket": 1100, "field jacket": 1000,
    "shearling jacket": 2200, "track jacket": 450, "vest": 500, "blazer": 900,
    "jeans": 750, "cargo pants": 650, "trousers": 550, "sweatpants": 550, "track pants": 400,
    "shorts": 350, "skirt": 350, "dress": 450,
    "low-top sneakers": 1100, "high-top sneakers": 1300, "running shoes": 1000, "chelsea boots": 1700,
    "combat boots": 2000, "work boots": 2200, "loafers": 1000, "derby shoes": 1100, "sandals": 700, "clogs": 800,
    "crossbody bag": 700, "tote bag": 900, "backpack": 1100, "wallet": 250, "belt": 350, "cap": 150,
    "beanie": 120, "scarf": 250, "sunglasses": 150,
}
# group -> (box L, W, H cm, packaging g). Garments go in a poly mailer / thin box, shoes ship in
# their shoebox inside a carton, outerwear and bags in a carton.
GROUPS = {
    "light": ((30, 22, 4), 120), "knit": ((32, 25, 7), 150), "bottoms": ((32, 25, 6), 150),
    "outerwear": ((40, 30, 10), 300), "heavy": ((45, 35, 10), 350), "footwear": ((36, 26, 14), 300),
    "boots": ((40, 32, 16), 350), "bag": ((42, 32, 18), 300), "small": ((22, 15, 6), 80),
    "cap": ((26, 22, 14), 120), "default": ((40, 30, 10), 200),
}
_GROUP_OF = {
    "light": ("t-shirt", "long sleeve tee", "button-up shirt", "polo shirt", "jersey", "tank top", "shorts", "skirt",
              "dress", "track jacket", "shell jacket"),
    "knit": ("hoodie", "zip hoodie", "sweatshirt", "flannel shirt", "knit sweater", "cardigan", "turtleneck", "vest",
             "fleece jacket"),
    "bottoms": ("jeans", "cargo pants", "trousers", "sweatpants", "track pants"),
    "outerwear": ("jacket", "puffer jacket", "bomber jacket", "denim jacket", "work jacket", "field jacket", "blazer"),
    "heavy": ("down parka", "trench coat", "overcoat", "leather jacket", "varsity jacket", "shearling jacket"),
    "footwear": ("low-top sneakers", "high-top sneakers", "running shoes", "loafers", "derby shoes", "sandals", "clogs"),
    "boots": ("chelsea boots", "combat boots", "work boots"),
    "bag": ("crossbody bag", "tote bag", "backpack"),
    "small": ("wallet", "belt", "scarf", "sunglasses", "beanie"),
    "cap": ("cap",),
}
GROUP = {c: g for g, cs in _GROUP_OF.items() for c in cs}
# When the title names no garment, fall back on the watch's niche.
NICHE_DEFAULT = {"footwear": "low-top sneakers", "outerwear": "jacket", "tops": "hoodie", "bottoms": "trousers",
                 "bags & accessories": "crossbody bag"}
DEFAULT_WEIGHT = 800

# Japanese words not in taxonomy's per-category query word (longest match wins) and Korean words.
_EXTRA_WORDS = {
    "leather jacket": ["ライダース", "レザージャケット", "가죽자켓", "가죽 자켓", "레더자켓", "레더 자켓", "라이더 자켓"],
    "down parka": ["ダウンコート", "롱패딩"], "puffer jacket": ["ダウン", "패딩", "다운자켓", "푸퍼"],
    "overcoat": ["コート", "코트"], "trench coat": ["トレンチ", "트렌치"], "blazer": ["ブレザー", "블레이저"],
    "jacket": ["ジャケット", "ブルゾン", "자켓", "재킷", "점퍼"], "hoodie": ["パーカー", "フーディー", "후드", "후디"],
    "sweatshirt": ["スウェット", "トレーナー", "맨투맨", "스웨트셔츠"], "t-shirt": ["Tシャツ", "ティーシャツ", "티셔츠", "반팔"],
    "long sleeve tee": ["ロンT", "긴팔"], "button-up shirt": ["シャツ", "셔츠", "블라우스", "ブラウス"],
    "knit sweater": ["ニット", "セーター", "니트", "스웨터"], "cardigan": ["カーディガン", "가디건"],
    "jeans": ["デニムパンツ", "ジーンズ", "청바지", "데님"], "trousers": ["パンツ", "スラックス", "바지", "팬츠", "슬랙스"],
    "shorts": ["ショートパンツ", "반바지", "쇼츠"], "skirt": ["スカート", "치마", "스커트"], "dress": ["ワンピース", "원피스", "드레스"],
    "low-top sneakers": ["スニーカー", "スニーカ", "운동화", "스니커즈", "신발", "シューズ", "靴"],
    "high-top sneakers": ["ハイカット", "하이탑"], "combat boots": ["ブーツ", "부츠", "워커"],
    "chelsea boots": ["サイドゴア", "첼시"], "loafers": ["ローファー", "로퍼"], "sandals": ["サンダル", "샌들", "슬리퍼"],
    "crossbody bag": ["バッグ", "ショルダー", "가방", "크로스백", "숄더백"], "tote bag": ["トート", "토트", "핸드백", "ハンドバッグ"],
    "backpack": ["リュック", "バックパック", "백팩"], "wallet": ["財布", "ウォレット", "지갑"], "belt": ["ベルト", "벨트"],
    "cap": ["キャップ", "帽子", "모자", "캡"], "beanie": ["ニット帽", "ビーニー", "비니"], "scarf": ["マフラー", "ストール", "머플러", "스카프"],
    "sunglasses": ["サングラス", "선글라스"], "vest": ["ベスト", "조끼", "베스트"],
}
_CJK_WORDS = sorted({(w, k) for k, v in taxonomy.CATEGORIES.items() if v[2] and " " not in v[2] for w in [v[2]]}
                    | {(w, k) for k, ws in _EXTRA_WORDS.items() for w in ws}, key=lambda x: -len(x[0]))


# Shoe model names that don't contain a shoe word, checked before anything else. Margiela's German Trainer is
# ジャーマントレーナー in Japanese, and トレーナー alone means "sweatshirt", so this must win over the garment words.
_SHOE_MODELS = re.compile(
    r"(?i)german[\s-]*(?:army[\s-]*)?trainers?|\bgats?\b|\breplica\b.{0,20}\b(?:sneakers?|trainers?|low|high)|\btrainers?\b"
    r"|geobasket|\bramones\b|\bdunks?\b(?!\s*(?:hoodie|tee|shirt|jacket))|air[\s-]*force[\s-]*1|\baf1\b|\bjordan\s*\d|\byeezy\s*(?:boost|350|700|slide)"
    r"|\bsamba\b|\bgazelle\b|\bnew balance\s*\d{3,4}\b|\bstan smith\b|\bchuck\s*70\b"
    r"|ジャーマン\s*トレーナー|ジオバスケット|ラモーンズ|ダンク|エアフォース|エアジョーダン|ジョーダン\s*\d|サンバ|ガゼル"
    r"|독일군|저먼\s*트레이너|지오바스켓|라몬즈|덩크|에어포스|조던\s*\d")
_TABI = re.compile(r"(?i)\btabi\b|足袋|タビ|타비")
_BOOT = re.compile(r"(?i)\bboots?\b|ブーツ|부츠")


def _shoe_model(text):
    if _TABI.search(text):
        return "chelsea boots" if _BOOT.search(text) else "loafers"
    if _SHOE_MODELS.search(text):
        return "high-top sneakers" if re.search(r"(?i)high|geobasket|ramones|ハイカット|ジオバスケット|ラモーンズ|하이|지오바스켓|라몬즈", text) else "low-top sneakers"
    return None


@lru_cache(maxsize=4096)
def category_of(text):
    """Garment category for a title in any of EN / JP / KR (None when nothing matches)."""
    if not text:
        return None
    k = _shoe_model(text)
    if k:
        return k
    k = taxonomy.find_category(text)
    if k:
        return k
    for w, k in _CJK_WORDS:
        if w in text:
            return k
    return None


def parcel(listing, niche=None):
    """{'category', 'weight_g' (packed), 'dims' (cm), 'basis'} for one listing."""
    en, orig = listing.get("title_en") or "", listing.get("title") or ""
    # a shoe model name in either title wins (a machine translation can turn トレーナー into "sweatshirt")
    cat = _shoe_model(en) or _shoe_model(orig) or category_of(en) or category_of(orig)
    basis = "title"
    if not cat and (niche or listing.get("niche")) in NICHE_DEFAULT:
        cat, basis = NICHE_DEFAULT[niche or listing.get("niche")], "category"
    grp = GROUPS[GROUP.get(cat, "default")]
    w = WEIGHTS.get(cat, DEFAULT_WEIGHT)
    if not cat:
        basis = "default"
    return {"category": cat, "weight_g": int(w + grp[1]), "dims": grp[0], "basis": basis}


def volumetric_g(dims, divisor=6000):
    l, w, h = dims
    return int(round(l * w * h / divisor * 1000))


# ---------------------------------------------------------------- 2. routes and rate tables
# Japan Post EMS (JPY). Zone 4 = USA, full 2026 table to 5 kg; other zones = published anchors,
# linearly interpolated between them (EMS is close to linear inside each band).
EMS_JP = {
    1: [(0.5, 1450), (1, 2200), (2, 3400), (5, 6400), (10, 10600)],
    2: [(0.5, 1900), (1, 3150), (2, 4550), (5, 8150), (10, 13350)],
    3: [(0.5, 3150), (1, 4400), (2, 6700), (5, 13000), (10, 23500)],
    4: [(0.5, 3900), (0.6, 4180), (0.7, 4460), (0.8, 4740), (0.9, 5020), (1, 5300), (1.25, 5990), (1.5, 6600),
        (1.75, 7290), (2, 7900), (2.5, 9100), (3, 10300), (3.5, 11500), (4, 12700), (4.5, 13900), (5, 15100),
        (6, 17500), (10, 27100)],
    5: [(0.5, 3600), (1, 5100), (2, 8100), (5, 17100), (10, 29700)],
}
# From 2027-02-01: new rates, 1 kg steps up to 6 kg (1 kg minimum), special surcharge folded in.
# Zones 2 and 5 were not in the published comparison: +25% on 2026 (the average of zones 1/3/4).
EMS_JP_2027_FROM = datetime.date(2027, 2, 1)
EMS_JP_2027 = {
    1: [(1, 2850), (2, 4300), (5, 8050), (10, 14000)],
    3: [(1, 5100), (2, 7700), (5, 14900), (10, 27400)],
    4: [(1, 7400), (2, 10300), (5, 18400), (10, 32400)],
}
EMS_JP_2027.update({z: [(kg, round(y * 1.25, -1)) for kg, y in EMS_JP[z] if kg >= 1] for z in (2, 5)})

BUYEE_SERVICE_JPY = 500        # per order, since 2026-04-01 (was 300)
JP_DOMESTIC_JPY = 1000         # seller -> Buyee warehouse when the listing doesn't say (150-1,500 typical)

# Korea Post K-Packet (KRW, <= 2 kg), official table.
KPACKET = {
    "US": [(0.5, 15280), (1, 23430), (2, 45690)], "JP": [(0.5, 9340), (1, 14090), (2, 20880)],
    "CN": [(0.5, 9620), (1, 14530), (2, 21520)], "HK": [(0.5, 8540), (1, 12890), (2, 19100)],
    "GB": [(0.5, 11470), (1, 17590), (2, 32590)], "FR": [(0.5, 12220), (1, 18750), (2, 28350)],
    "DE": [(0.5, 12090), (1, 18550), (2, 28620)], "CA": [(0.5, 12310), (1, 18890), (2, 33800)],
    "AU": [(0.5, 10360), (1, 15890), (2, 26090)], "ES": [(0.5, 12060), (1, 18490), (2, 29170)],
}
# Korea Post EMS goods (KRW). 2 kg / 5 kg = 2026-07-01 table; lighter steps = the older official table
# scaled by the same country's 2026/old ratio at 2 kg; countries without 2026 figures use their
# neighbour's ratio (CA as US, DE/ES as FR/GB).
_EMS_KR_OLD = {
    "US": [(0.5, 26500), (1, 33500), (1.5, 40500), (2, 47500), (3, 61000), (5, 88000)],
    "JP": [(0.5, 23500), (1, 25500), (1.5, 28500), (2, 33000), (3, 36500), (5, 43000)],
    "CN": [(0.5, 23500), (1, 26500), (1.5, 30000), (2, 32500), (3, 35500), (5, 42000)],
    "HK": [(0.5, 22500), (1, 24500), (1.5, 26500), (2, 28500), (3, 31500), (5, 37000)],
    "GB": [(0.5, 33000), (1, 37000), (1.5, 41000), (2, 44500), (3, 51500), (5, 65500)],
    "FR": [(0.5, 26000), (1, 29500), (1.5, 33000), (2, 36500), (3, 43000), (5, 56500)],
    "DE": [(0.5, 30500), (1, 35000), (1.5, 39000), (2, 43500), (3, 50500), (5, 65000)],
    "ES": [(0.5, 28500), (1, 32500), (1.5, 37000), (2, 41500), (3, 49500), (5, 66500)],
    "CA": [(0.5, 29000), (1, 33000), (1.5, 37000), (2, 41500), (3, 49000), (5, 64500)],
    "AU": [(0.5, 23000), (1, 29000), (1.5, 35000), (2, 41500), (3, 51000), (5, 70000)],
    "TW": [(0.5, 17500), (1, 19000), (1.5, 21000), (2, 22500), (3, 25500), (5, 31000)],
}
_EMS_KR_2026 = {"US": (68500, 128500), "JP": (35500, 43500), "CN": (26500, 39000), "HK": (32000, 39000),
                "GB": (55500, 91000), "FR": (45000, 73500), "AU": (55000, 81000)}
_RATIO_AS = {"CA": "US", "DE": "FR", "ES": "FR", "TW": "HK"}


def _ems_kr_table():
    out = {}
    for c, rows in _EMS_KR_OLD.items():
        ref = c if c in _EMS_KR_2026 else _RATIO_AS[c]
        r = _EMS_KR_2026[ref][0] / dict(_EMS_KR_OLD[ref])[2]
        t = [(kg, round(v * r, -2)) for kg, v in rows if kg < 2]
        if c in _EMS_KR_2026:
            t += [(2, _EMS_KR_2026[c][0]), (5, _EMS_KR_2026[c][1])]
        else:
            t += [(kg, round(v * r, -2)) for kg, v in rows if kg >= 2]
        out[c] = t
    return out


EMS_KR = _ems_kr_table()
KR_DOMESTIC_KRW = 4000         # seller -> partner warehouse (Bunjang checkout); Bunjang's own example is ~$4
KR_FORWARD_KRW = 5000          # partner forwarding/packing fee per parcel

# VSP Consignment (Calgary) ships direct (USD).
CA_FLAT = {"US": 25.0, "CA": 12.0}
CA_FLAT_OTHER = 45.0

# Marrkt (UK), GBP, from marrkt.com/policies/shipping-policy (2026-12-28): UK DPD 6.50 (free over 50), Europe DHL
# 12-18 by road, everywhere else 25 by DHL air. Its storefront says "USA - No taxes, tariffs or duties!".
UK_DOMESTIC_GBP, UK_FREE_OVER_GBP, UK_EU_GBP, UK_WORLD_GBP = 6.5, 50, 18, 25


def _interp(table, kg):
    """Price at `kg` from (kg, price) anchors: exact step, linear between anchors, slope-extended past the end."""
    if kg <= table[0][0]:
        return float(table[0][1])
    for (k0, p0), (k1, p1) in zip(table, table[1:]):
        if kg <= k1:
            return p0 + (p1 - p0) * (kg - k0) / (k1 - k0)
    (k0, p0), (k1, p1) = table[-2], table[-1]
    return p1 + (p1 - p0) * (kg - k1) / (k1 - k0)


def ems_jp_step(kg, new=False):
    """Japan Post EMS weight steps (charged weight)."""
    import math
    if new:
        return max(1.0, math.ceil(kg)) if kg <= 6 else math.ceil(kg)
    if kg <= 0.5:
        return 0.5
    if kg <= 1:
        return math.ceil(kg * 10 - 1e-9) / 10
    if kg <= 2:
        return math.ceil(kg * 4 - 1e-9) / 4
    if kg <= 6:
        return math.ceil(kg * 2 - 1e-9) / 2
    return float(math.ceil(kg))


def ems_jp_jpy(kg, zone, on=None):
    new = (on or datetime.date.today()) >= EMS_JP_2027_FROM
    t = (EMS_JP_2027 if new else EMS_JP)[zone]
    return round(_interp(t, ems_jp_step(kg, new)), -1)


def _kr_step(kg):
    import math
    return 0.5 if kg <= 0.5 else math.ceil(kg * 2 - 1e-9) / 2


# ---------------------------------------------------------------- 3. destinations
# code -> (name, duty rate, duty-free below USD (item value), VAT/GST/sales tax rate, tax-free below USD,
#          carrier customs-handling fee USD, note). Rates are for apparel/footwear and approximate.
_EU_VAT = {"DE": ("Germany", .19), "FR": ("France", .20), "IT": ("Italy", .22), "ES": ("Spain", .21),
           "NL": ("Netherlands", .21), "BE": ("Belgium", .21), "IE": ("Ireland", .23), "AT": ("Austria", .20),
           "SE": ("Sweden", .25), "DK": ("Denmark", .25), "FI": ("Finland", .255), "PT": ("Portugal", .23),
           "PL": ("Poland", .23)}
COUNTRIES = {
    "US": ("United States", .125, 0, 0, 0, 0, "No de minimis since Aug 2025; ~12% MFN + 0.5% S301 on JP/KR apparel"),
    "CA": ("Canada", .18, 15, .05, 15, 7, "18% apparel duty unless made in JP/KR (CPTPP/CKFTA); GST 5% (HST provinces up to 15%)"),
    "GB": ("United Kingdom", .12, 170, .20, 0, 10, "VAT 20% on everything; duty above GBP 135; Royal Mail/courier fee"),
    "AU": ("Australia", .05, 650, .10, 0, 0, "GST 10% collected at checkout by Buyee; duty above AUD 1,000"),
    "NZ": ("New Zealand", .10, 600, .15, 0, 0, "GST 15% collected at checkout; duty above NZD 1,000"),
    "JP": ("Japan", .10, 105, .10, 105, 2, "Personal imports taxed on 60% of value; JPY 10,000 threshold"),
    "KR": ("South Korea", .13, 150, .10, 150, 0, "Duty 13% + VAT 10% above USD 150 (personal use)"),
    "CN": ("China", 0, 0, .20, 7, 0, "Postal tax ~20% on apparel"),
    "HK": ("Hong Kong", 0, 0, 0, 0, 0, "Free port: no duty or VAT on apparel"),
    "TW": ("Taiwan", .12, 65, .05, 65, 0, "Duty + 5% business tax above TWD 2,000"),
    "SG": ("Singapore", 0, 0, .09, 0, 0, "GST 9% collected at checkout"),
    "MX": ("Mexico", .19, 50, .16, 50, 0, "Courier simplified rate ~19% + IVA above USD 50"),
    "BR": ("Brazil", .60, 0, .17, 0, 3, "Remessa Conforme: 60% import tax + ICMS ~17%"),
}
for _c, (_n, _v) in _EU_VAT.items():
    COUNTRIES[_c] = (_n, .12, 160, _v, 0, 7, f"EU: VAT {_v*100:g}%; 12% duty above EUR 150, EUR 3 per item below (since 2026-07-01)")
COUNTRIES["ZZ"] = ("Other country", .10, 0, .15, 0, 5, "Generic estimate: ~10% duty + ~15% tax")
EU = set(_EU_VAT)
DEFAULT_COUNTRY = "US"

# Japan Post EMS zones (from Japan)
_JP_ZONE = {"CN": 1, "KR": 1, "TW": 1, "HK": 2, "SG": 2, "US": 4, "BR": 5, "ZZ": 3}
# Korea Post: nearest country with a published table
_KR_AS = {"NZ": "AU", "SG": "HK", "TW": "HK", "MX": "US", "BR": "US", "ZZ": "US", "IT": "FR", "NL": "DE", "BE": "FR",
          "IE": "GB", "AT": "DE", "SE": "DE", "DK": "DE", "FI": "DE", "PT": "ES", "PL": "DE"}
ORIGIN = {"Yahoo JP": "jp", "Rakuma": "jp", "Bunjang": "kr", "VSP": "ca",
          "eBay UK": "gb", "eBay DE": "de", "eBay FR": "fr", "eBay IT": "it",
          "Kindal": "jp", "TreFac Style": "jp", "Marrkt": "marrkt"}
ORIGIN_COUNTRY = {"jp": "JP", "kr": "KR", "ca": "CA", "us": "US", "gb": "GB", "de": "DE", "fr": "FR", "it": "IT",
                  "marrkt": "GB"}
ROUTE_LABEL = {"jp": "Buyee proxy + Japan Post EMS", "kr": "Bunjang warehouse partner + Korea Post",
               "ca": "VSP Consignment direct", "marrkt": "Marrkt direct (DHL)", "us": "US domestic",
               "gb": "eBay UK seller ships direct", "de": "eBay Germany seller ships direct",
               "fr": "eBay France seller ships direct", "it": "eBay Italy seller ships direct"}
# eBay international sellers quote their own shipping to the US (listing['shipping'], USD). For other destinations,
# or when no price is stated, a tracked international parcel from the UK/EU is estimated by packed weight.
SELLER_SHIPS = {"gb", "de", "fr", "it"}
EUROPE_PARCEL = (22.0, 13.0)      # USD: base + per kg, tracked international (Royal Mail / DHL Paket / La Poste)
EUROPE_INTRA = (12.0, 6.0)        # within the EU, or UK<->EU without customs detail


def norm_country(c):
    c = (c or "").strip().upper()
    if c == "UK":
        c = "GB"
    return c if c in COUNTRIES else DEFAULT_COUNTRY


def country_options():
    """[(code, name)] sorted by name, 'Other' last (for the picker)."""
    opts = sorted(((k, v[0]) for k, v in COUNTRIES.items() if k != "ZZ"), key=lambda x: x[1])
    return opts + [("ZZ", COUNTRIES["ZZ"][0])]


def origin_of(listing):
    if listing.get("landed") in ORIGIN_COUNTRY and listing.get("landed") != "us":
        return listing["landed"]
    o = ORIGIN.get(listing.get("platform") or "")
    if o:
        return o
    return "jp" if listing.get("import") else "us"


def _fx(cur):
    """USD per unit without ever touching the network (scan/request paths stay fast and offline-safe)."""
    from . import sources
    import os
    env = os.environ.get(f"DS_{cur}_USD")
    if env:
        return float(env)
    hit = sources._FX.get(cur)
    return hit[0] if hit and hit[0] else sources._FX_FALLBACK[cur]


def import_charges(price, ship, country, duty_override=None):
    """(duty, tax, handling) in USD on an item of `price` shipped for `ship`."""
    name, duty, duty_free, vat, vat_free, handling, _ = COUNTRIES[country]
    if duty_override is not None and country == "US":
        duty = float(duty_override)
    if country in EU and price <= duty_free:
        d = 3.0 * _fx("EUR")                     # EUR 3 flat per item on low-value parcels
    else:
        d = duty * price if price > duty_free else 0.0
    if country == "JP":
        d *= 0.6
    base = price + ship + d
    if country == "JP":
        base = price * 0.6
    t = vat * base if price > vat_free else 0.0
    if not (d or t):
        handling = 0
    return round(d, 2), round(t, 2), float(handling)


def quote(listing, country=None, watch=None, niche=None, on=None):
    """Full landed-cost estimate for one listing to `country` (USD). Returns None for a US-marketplace
    listing going abroad (that seller's own international rates are not modelled)."""
    country = norm_country(country)
    watch = watch or {}
    origin = origin_of(listing)
    try:
        price = float(listing.get("price") or 0)
    except (TypeError, ValueError):
        price = 0.0
    p = parcel(listing, niche or watch.get("niche"))
    dest_home = ORIGIN_COUNTRY[origin] == country
    if origin == "us":
        if country != "US":
            return None
        return dict(p, origin="us", country=country, route=ROUTE_LABEL["us"], method="seller's domestic shipping",
                    chargeable_g=p["weight_g"], domestic=0.0, fees=0.0, intl=0.0, duty=0.0, tax=0.0,
                    handling=0.0, total=0.0, override=False)
    domestic = fees = intl = 0.0
    method = ""
    chargeable = p["weight_g"]
    ship_override = watch.get("import_ship")
    if origin == "jp":
        jpy = _fx("JPY")
        if listing.get("shipping") is None and listing.get("platform") != "Rakuma":   # Rakuma prices include it
            domestic = JP_DOMESTIC_JPY * jpy
        if not dest_home:
            fees = BUYEE_SERVICE_JPY * jpy
            zone = _JP_ZONE.get(country, 3)
            new = (on or datetime.date.today()) >= EMS_JP_2027_FROM
            step = ems_jp_step(chargeable / 1000, new)
            intl = ems_jp_jpy(chargeable / 1000, zone, on) * jpy
            method = f"Japan Post EMS zone {zone}, {step:g} kg" + (" (2027 rates)" if new else "")
        else:
            method = "domestic (Japan)"
    elif origin == "kr":
        krw = _fx("KRW")
        if listing.get("shipping") is None:
            domestic = KR_DOMESTIC_KRW * krw
        if not dest_home:
            fees = KR_FORWARD_KRW * krw
            chargeable = max(p["weight_g"], volumetric_g(p["dims"]))
            kg = _kr_step(chargeable / 1000)
            to = country if country in KPACKET or country in EMS_KR else _KR_AS.get(country, "US")
            if to in EU and to not in EMS_KR:
                to = "DE"
            if kg <= 2 and to in KPACKET:
                intl, method = _interp(KPACKET[to], kg) * krw, f"Korea Post K-Packet, {kg:g} kg"
            else:
                intl, method = _interp(EMS_KR.get(to, EMS_KR["US"]), kg) * krw, f"Korea Post EMS, {kg:g} kg"
        else:
            method = "domestic (Korea)"
    elif origin == "marrkt":
        gbp = _fx("GBP")
        if dest_home:
            domestic = 0.0 if price >= UK_FREE_OVER_GBP * gbp else UK_DOMESTIC_GBP * gbp
            method = "domestic (UK)"
        else:
            intl = (UK_EU_GBP if country in EU else UK_WORLD_GBP) * gbp
            method = "Marrkt DHL flat rate"
    elif origin in SELLER_SHIPS:
        home = ORIGIN_COUNTRY[origin]
        stated = listing.get("shipping")
        if dest_home:
            method = f"domestic ({COUNTRIES[home][0]})"
        elif country == "US" and stated is not None:
            intl, method = float(stated), "seller's stated shipping to the US"
        else:
            base, per = EUROPE_INTRA if (home in EU or home == "GB") and (country in EU or country == "GB") \
                else EUROPE_PARCEL
            intl = base + per * chargeable / 1000
            method = "estimated tracked parcel"
    else:   # ca
        intl = CA_FLAT.get(country, CA_FLAT_OTHER)
        method = "VSP flat rate"
    override = False
    if ship_override and country == "US" and not dest_home:
        intl, override, method = float(ship_override), True, "watch's shipping override"
    intra_eu = ORIGIN_COUNTRY[origin] in EU and country in EU    # EU single market: no customs
    d, t, h = (0.0, 0.0, 0.0) if dest_home or intra_eu else import_charges(
        price, intl, country, watch.get("import_duty") if country == "US" else None)
    if origin == "marrkt" and country == "US":
        d = t = h = 0.0                          # the shop covers US import charges
    total = domestic + fees + intl + d + t + h
    return dict(p, origin=origin, country=country, route=ROUTE_LABEL[origin], method=method, chargeable_g=chargeable,
                domestic=round(domestic, 2), fees=round(fees, 2), intl=round(intl, 2), duty=d, tax=t, handling=h,
                total=round(total, 2), override=override)


def summary(q):
    """Compact JSON-safe version for feed.json / api/search / data attributes."""
    if not q:
        return None
    return {k: q[k] for k in ("country", "origin", "method", "category", "weight_g", "chargeable_g", "domestic",
                              "fees", "intl", "duty", "tax", "handling", "total")} | {"dims_cm": list(q["dims"])}


def breakdown(q):
    """One-line human tooltip."""
    if not q:
        return ""
    parts = [f"{q['category'] or 'item'} ~{q['weight_g']/1000:.1f} kg packed"]
    if q["chargeable_g"] != q["weight_g"]:
        parts.append(f"billed {q['chargeable_g']/1000:.1f} kg (size)")
    parts.append(q["method"])
    for k, lab in (("domestic", "domestic"), ("fees", "proxy fee"), ("intl", "intl shipping"), ("duty", "duty"),
                   ("tax", "VAT/tax"), ("handling", "customs fee")):
        if q[k]:
            parts.append(f"{lab} ${q[k]:,.0f}")
    return " · ".join(parts) + f" → {COUNTRIES[q['country']][0]}"


# ---------------------------------------------------------------- flip math for the visitor's country
def localize(rows, country, watches=None):
    """Re-price each scored row's landed cost for the visitor's `country` and redo the flip math
    (net profit, ROI, score) with it. Adds row['ship'] (the quote) on every row. In place; returns rows."""
    country = norm_country(country)
    watches = watches or {}
    for r in rows:
        w = watches.get(r.get("watch_id")) or {}
        q = quote(r, country, w, r.get("niche") or w.get("niche"))
        r["ship"] = q
        m = r.get("math")
        if not m or not m.get("market") or q is None:
            continue
        old = float(m.get("import_cost") or 0)
        new = q["total"] if origin_of(r) != "us" else 0.0
        if abs(new - old) < 0.005:
            continue
        cost = float(m.get("cost") or 0) - old + new
        net = float(m.get("net_profit") or 0) + old - new
        disc = float(m.get("discount") or 0)
        conf = float(m.get("confidence") or 0)
        raw = 0.55 * min(1.0, max(0.0, disc) / 0.40) + 0.45 * min(1.0, max(0.0, net / cost if cost else 0) / 0.50)
        m = dict(m, import_cost=round(new, 2), cost=round(cost, 2), net_profit=round(net, 2),
                 roi=round(net / cost, 3) if cost else 0.0, score=round(100 * raw * conf, 1), ship_country=country)
        r["math"] = m
        r["score"] = m["score"]
    return rows


def annotate(rows, country):
    """Attach row['ship'] to unscored rows (image search results)."""
    country = norm_country(country)
    for r in rows:
        r["ship"] = quote(r, country)
    return rows
