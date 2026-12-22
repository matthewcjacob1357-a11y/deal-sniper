"""Fashion vocabulary for zero-shot photo tagging and live-search routing.

CATEGORIES/COLORS/STYLES/BRANDS hold the CLIP text prompts (embedded once, offline, by
tools/build_tag_embeddings.py into assets/clip_tags.npz) plus the marketplace routing for
each label: English and Japanese query words, Grailed designer slug / category, Poshmark
brand slug / category. Pure data + string helpers; no model needed at runtime."""
import re, unicodedata

# key: (prompts, en query, jp query, grailed category, poshmark category, niche)
CATEGORIES = {
    "hoodie": (["a hoodie", "a hooded sweatshirt"], "hoodie", "パーカー", "tops", "Men-Sweaters", "tops"),
    "zip hoodie": (["a zip-up hoodie"], "zip hoodie", "ジップパーカー", "tops", "Men-Sweaters", "tops"),
    "sweatshirt": (["a crewneck sweatshirt"], "sweatshirt", "スウェット", "tops", "Men-Sweaters", "tops"),
    "t-shirt": (["a t-shirt", "a graphic tee"], "t-shirt", "Tシャツ", "tops", "Men-Shirts", "tops"),
    "long sleeve tee": (["a long sleeve t-shirt"], "long sleeve", "ロンT", "tops", "Men-Shirts", "tops"),
    "button-up shirt": (["a button-up shirt", "a collared dress shirt"], "shirt", "シャツ", "tops", "Men-Shirts", "tops"),
    "flannel shirt": (["a plaid flannel shirt"], "flannel", "ネルシャツ", "tops", "Men-Shirts", "tops"),
    "polo shirt": (["a polo shirt"], "polo", "ポロシャツ", "tops", "Men-Shirts", "tops"),
    "knit sweater": (["a knit sweater", "a wool jumper"], "sweater", "ニット", "tops", "Men-Sweaters", "tops"),
    "cardigan": (["a cardigan"], "cardigan", "カーディガン", "tops", "Men-Sweaters", "tops"),
    "turtleneck": (["a turtleneck sweater"], "turtleneck", "タートルネック", "tops", "Men-Sweaters", "tops"),
    "jersey": (["a sports jersey"], "jersey", "ジャージ", "tops", "Men-Shirts", "tops"),
    "tank top": (["a tank top"], "tank top", "タンクトップ", "tops", "Men-Shirts", "tops"),
    "jacket": (["a jacket"], "jacket", "ジャケット", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "puffer jacket": (["a puffer jacket", "a quilted down jacket"], "puffer", "ダウンジャケット", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "down parka": (["a long down parka with a hood"], "parka", "ダウンコート", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "trench coat": (["a trench coat"], "trench coat", "トレンチコート", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "overcoat": (["a long wool overcoat"], "coat", "コート", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "leather jacket": (["a leather jacket", "a leather biker jacket"], "leather jacket", "レザージャケット", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "bomber jacket": (["a bomber jacket", "a flight jacket"], "bomber", "ボンバージャケット", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "denim jacket": (["a denim jacket"], "denim jacket", "デニムジャケット", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "varsity jacket": (["a varsity letterman jacket"], "varsity jacket", "スタジャン", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "shell jacket": (["a technical waterproof shell jacket", "a rain jacket"], "shell jacket", "マウンテンパーカー", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "fleece jacket": (["a fleece jacket"], "fleece", "フリース", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "work jacket": (["a canvas work jacket", "a chore coat"], "work jacket", "ワークジャケット", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "field jacket": (["a military field jacket"], "field jacket", "ミリタリージャケット", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "shearling jacket": (["a shearling jacket"], "shearling", "ムートン", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "track jacket": (["a track jacket"], "track jacket", "トラックジャケット", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "vest": (["a puffer vest", "a gilet"], "vest", "ベスト", "outerwear", "Men-Jackets_&_Coats", "outerwear"),
    "blazer": (["a blazer", "a suit jacket"], "blazer", "テーラードジャケット", "tailoring", "Men-Suits_&_Blazers", "outerwear"),
    "jeans": (["a pair of jeans", "denim pants"], "jeans", "デニム", "bottoms", "Men-Jeans", "bottoms"),
    "cargo pants": (["cargo pants"], "cargo pants", "カーゴパンツ", "bottoms", "Men-Pants", "bottoms"),
    "trousers": (["tailored trousers", "slacks"], "trousers", "スラックス", "bottoms", "Men-Pants", "bottoms"),
    "sweatpants": (["sweatpants", "joggers"], "sweatpants", "スウェットパンツ", "bottoms", "Men-Pants", "bottoms"),
    "track pants": (["track pants"], "track pants", "トラックパンツ", "bottoms", "Men-Pants", "bottoms"),
    "shorts": (["a pair of shorts"], "shorts", "ショーツ", "bottoms", "Men-Shorts", "bottoms"),
    "skirt": (["a skirt"], "skirt", "スカート", "bottoms", "Women-Skirts", "bottoms"),
    "dress": (["a dress"], "dress", "ワンピース", "tops", "Women-Dresses", "tops"),
    "low-top sneakers": (["low-top sneakers", "a pair of sneakers"], "sneakers", "スニーカー", "footwear", "Men-Shoes", "footwear"),
    "high-top sneakers": (["high-top sneakers"], "high top sneakers", "ハイカット スニーカー", "footwear", "Men-Shoes", "footwear"),
    "running shoes": (["running shoes", "trail running shoes"], "running shoes", "ランニングシューズ", "footwear", "Men-Shoes", "footwear"),
    "chelsea boots": (["chelsea boots"], "chelsea boots", "サイドゴアブーツ", "footwear", "Men-Shoes", "footwear"),
    "combat boots": (["lace-up combat boots"], "boots", "ブーツ", "footwear", "Men-Shoes", "footwear"),
    "work boots": (["leather work boots"], "work boots", "ワークブーツ", "footwear", "Men-Shoes", "footwear"),
    "loafers": (["loafers", "leather loafers"], "loafers", "ローファー", "footwear", "Men-Shoes", "footwear"),
    "derby shoes": (["leather derby dress shoes"], "derby shoes", "レザーシューズ", "footwear", "Men-Shoes", "footwear"),
    "sandals": (["sandals", "slides"], "sandals", "サンダル", "footwear", "Men-Shoes", "footwear"),
    "clogs": (["clogs"], "clogs", "クロッグ", "footwear", "Men-Shoes", "footwear"),
    "crossbody bag": (["a crossbody bag", "a shoulder bag"], "crossbody bag", "ショルダーバッグ", "accessories", "Men-Bags", "bags & accessories"),
    "tote bag": (["a tote bag", "a leather handbag"], "tote bag", "トートバッグ", "accessories", "Men-Bags", "bags & accessories"),
    "backpack": (["a backpack"], "backpack", "リュック", "accessories", "Men-Bags", "bags & accessories"),
    "wallet": (["a wallet"], "wallet", "財布", "accessories", "Men-Accessories", "bags & accessories"),
    "belt": (["a belt"], "belt", "ベルト", "accessories", "Men-Accessories", "bags & accessories"),
    "cap": (["a baseball cap"], "cap", "キャップ", "accessories", "Men-Accessories", "bags & accessories"),
    "beanie": (["a beanie"], "beanie", "ニット帽", "accessories", "Men-Accessories", "bags & accessories"),
    "scarf": (["a scarf"], "scarf", "マフラー", "accessories", "Men-Accessories", "bags & accessories"),
    "sunglasses": (["sunglasses"], "sunglasses", "サングラス", "accessories", "Men-Accessories", "bags & accessories"),
}

# key: (prompts, en, jp)
COLORS = {
    "black": (["black clothing"], "black", "黒"), "white": (["white clothing"], "white", "白"),
    "grey": (["grey clothing"], "grey", "グレー"), "navy": (["navy blue clothing"], "navy", "ネイビー"),
    "blue": (["light blue clothing"], "blue", "ブルー"), "red": (["red clothing"], "red", "赤"),
    "green": (["green clothing"], "green", "グリーン"), "olive": (["olive green clothing"], "olive", "オリーブ"),
    "brown": (["brown clothing"], "brown", "ブラウン"), "beige": (["beige clothing", "tan clothing"], "beige", "ベージュ"),
    "cream": (["cream off-white clothing"], "cream", "アイボリー"), "yellow": (["yellow clothing"], "yellow", "イエロー"),
    "orange": (["orange clothing"], "orange", "オレンジ"), "pink": (["pink clothing"], "pink", "ピンク"),
    "purple": (["purple clothing"], "purple", "パープル"), "camo": (["camouflage print clothing"], "camo", "迷彩"),
    "multicolor": (["colorful multicolor clothing"], "", ""),
}

# key: (prompts, en, jp)
STYLES = {
    "distressed": (["distressed ripped clothing"], "distressed", "ダメージ"),
    "washed": (["faded washed clothing"], "washed", "ウォッシュ"),
    "plaid": (["plaid tartan pattern"], "plaid", "チェック"),
    "striped": (["striped clothing"], "striped", "ボーダー"),
    "graphic print": (["clothing with a big graphic print"], "graphic", "プリント"),
    "logo": (["clothing with a large logo"], "logo", "ロゴ"),
    "minimalist": (["plain minimalist clothing with no logo"], "", ""),
    "avant-garde": (["avant-garde draped designer clothing"], "", ""),
    "techwear": (["technical outdoor gear"], "", ""),
    "workwear": (["rugged canvas workwear"], "", ""),
    "quilted": (["quilted puffy fabric"], "quilted", "キルティング"),
    "patchwork": (["patchwork clothing"], "patchwork", "パッチワーク"),
    "embroidered": (["embroidered clothing"], "embroidered", "刺繍"),
    "leather": (["smooth leather"], "leather", "レザー"),
    "suede": (["suede"], "suede", "スエード"),
    "denim": (["denim fabric"], "denim", "デニム"),
    "wool": (["wool fabric"], "wool", "ウール"),
    "corduroy": (["corduroy fabric"], "corduroy", "コーデュロイ"),
    "nylon": (["shiny nylon fabric"], "nylon", "ナイロン"),
    "knit": (["chunky cable knit"], "knit", "ニット"),
    "mesh": (["mesh sneaker upper"], "mesh", "メッシュ"),
}

# key: (aliases, grailed slug, poshmark brand, jp name, prompt cue)
BRANDS = {
    "Acne Studios": (["acne"], "acne-studios", "Acne_Studios", "アクネストゥディオズ", "an Acne Studios garment with a square face patch"),
    "Adidas": (["adidas", "samba", "gazelle", "superstar"], "adidas", "adidas", "アディダス", "Adidas clothing with three stripes and trefoil logo"),
    "Alexander McQueen": (["mcqueen"], "alexander-mcqueen", "Alexander_McQueen", "アレキサンダーマックイーン", "Alexander McQueen oversized sneakers"),
    "Amiri": (["amiri"], "amiri", "AMIRI", "アミリ", "Amiri distressed jeans"),
    "Arc'teryx": (["arcteryx", "arc teryx", "arc'teryx"], "arcteryx", "Arc'teryx", "アークテリクス", "an Arc'teryx jacket with the bird logo"),
    "Balenciaga": (["balenciaga", "balenci"], "balenciaga", "Balenciaga", "バレンシアガ", "Balenciaga oversized logo clothing"),
    "Bape": (["bape", "a bathing ape"], "a-bathing-ape", "A_Bathing_Ape", "ア ベイシング エイプ", "a BAPE camo shark hoodie"),
    "Barbour": (["barbour"], "barbour", "Barbour", "バブアー", "a Barbour waxed cotton jacket"),
    "Birkenstock": (["birkenstock"], "birkenstock", "Birkenstock", "ビルケンシュトック", "Birkenstock cork footbed sandals or clogs"),
    "Bottega Veneta": (["bottega"], "bottega-veneta", "Bottega_Veneta", "ボッテガヴェネタ", "Bottega Veneta woven intrecciato leather"),
    "Burberry": (["burberry"], "burberry", "Burberry", "バーバリー", "Burberry nova check pattern"),
    "Canada Goose": (["canada goose"], "canada-goose", "Canada_Goose", "カナダグース", "a Canada Goose parka with the round arm patch"),
    "Carhartt WIP": (["carhartt"], "carhartt-wip", "Carhartt_WIP", "カーハート", "a Carhartt canvas work jacket"),
    "Celine": (["celine", "céline"], "celine", "Celine", "セリーヌ", "Celine minimalist luxury clothing"),
    "Chrome Hearts": (["chrome hearts"], "chrome-hearts", "Chrome_Hearts", "クロムハーツ", "Chrome Hearts gothic cross print"),
    "Comme des Garçons": (["comme des garcons", "cdg", "comme des garçons"], "comme-des-garcons", "Comme_des_Garcons", "コムデギャルソン", "Comme des Garçons PLAY heart logo"),
    "Common Projects": (["common projects"], "common-projects", "Common_Projects", "コモンプロジェクト", "Common Projects minimalist white leather sneakers with gold numbers"),
    "Converse": (["converse", "chuck taylor"], "converse", "Converse", "コンバース", "Converse Chuck Taylor canvas sneakers"),
    "Corteiz": (["corteiz", "crtz"], "corteiz", "Corteiz", "コルテイズ", "Corteiz Alcatraz logo clothing"),
    "Dior": (["dior"], "dior", "Dior", "ディオール", "Dior luxury clothing with oblique monogram"),
    "Dr. Martens": (["dr martens", "doc martens", "dr. martens"], "dr-martens", "Dr._Martens", "ドクターマーチン", "Dr. Martens boots with yellow stitching"),
    "Essentials": (["essentials", "fear of god", "fog"], "fear-of-god", "Fear_of_God", "フィアオブゴッド", "Fear of God Essentials hoodie with rubber logo"),
    "Gallery Dept": (["gallery dept", "gallery department"], "gallery-dept", "Gallery_Dept.", "ギャラリーデプト", "Gallery Dept paint splattered flared jeans"),
    "Golden Goose": (["golden goose"], "golden-goose", "Golden_Goose", "ゴールデングース", "Golden Goose distressed sneakers with star"),
    "Gucci": (["gucci"], "gucci", "Gucci", "グッチ", "Gucci GG monogram with green and red web stripe"),
    "Helmut Lang": (["helmut lang"], "helmut-lang", "Helmut_Lang", "ヘルムートラング", "Helmut Lang minimalist clothing"),
    "Hermès": (["hermes", "hermès"], "hermes", "Hermes", "エルメス", "Hermès luxury leather"),
    "Issey Miyake": (["issey miyake", "homme plisse", "pleats please"], "issey-miyake", "Issey_Miyake", "イッセイミヤケ", "Issey Miyake pleated clothing"),
    "Kapital": (["kapital"], "kapital", "Kapital", "キャピタル", "Kapital boro patchwork clothing"),
    "Levi's": (["levis", "levi's", "levi"], "levis", "Levi's", "リーバイス", "Levi's denim with red tab"),
    "Loewe": (["loewe"], "loewe", "Loewe", "ロエベ", "Loewe anagram luxury clothing"),
    "Louis Vuitton": (["louis vuitton", "lv"], "louis-vuitton", "Louis_Vuitton", "ルイヴィトン", "Louis Vuitton monogram canvas"),
    "Maison Margiela": (["margiela", "mm6"], "maison-margiela", "Maison_Margiela", "マルジェラ", "Maison Margiela tabi split-toe shoes or German army trainers"),
    "Maison Mihara Yasuhiro": (["mihara", "mmy"], "maison-mihara-yasuhiro", "Maison_Mihara_Yasuhiro", "ミハラヤスヒロ", "Maison Mihara Yasuhiro sneakers with melted chunky soles"),
    "Moncler": (["moncler"], "moncler", "Moncler", "モンクレール", "a glossy Moncler puffer jacket with the felt logo patch"),
    "New Balance": (["new balance"], "new-balance", "New_Balance", "ニューバランス", "New Balance grey suede running sneakers with N logo"),
    "Nike": (["nike", "jordan", "air force", "dunk", "air max"], "nike", "Nike", "ナイキ", "Nike clothing or sneakers with the swoosh"),
    "Off-White": (["off-white", "off white"], "off-white", "Off-White", "オフホワイト", "Off-White diagonal stripes and zip tie"),
    "Our Legacy": (["our legacy"], "our-legacy", "Our_Legacy", "アワーレガシー", "Our Legacy minimalist Scandinavian clothing"),
    "Palace": (["palace"], "palace", "Palace", "パレス", "Palace skateboards tri-ferg triangle logo"),
    "Patagonia": (["patagonia"], "patagonia", "Patagonia", "パタゴニア", "a Patagonia fleece with the mountain logo"),
    "Prada": (["prada"], "prada", "Prada", "プラダ", "Prada black nylon with the triangle logo plaque"),
    "Ralph Lauren": (["ralph lauren", "polo ralph", "rrl"], "ralph-lauren", "Polo_by_Ralph_Lauren", "ラルフローレン", "Polo Ralph Lauren with the polo pony logo"),
    "Raf Simons": (["raf simons"], "raf-simons", "Raf_Simons", "ラフシモンズ", "Raf Simons avant-garde clothing"),
    "Red Wing": (["red wing"], "red-wing", "Red_Wing", "レッドウィング", "Red Wing moc toe leather work boots"),
    "Represent": (["represent"], "represent", "Represent", "リプレゼント", "Represent streetwear hoodie"),
    "Rick Owens": (["rick owens", "drkshdw", "geobasket", "ramones"], "rick-owens", "Rick_Owens", "リックオウエンス", "Rick Owens dark avant-garde clothing or Geobasket sneakers"),
    "Saint Laurent": (["saint laurent", "ysl"], "saint-laurent-paris", "Saint_Laurent", "サンローラン", "Saint Laurent slim black leather jacket"),
    "Sacai": (["sacai"], "sacai", "Sacai", "サカイ", "Sacai hybrid layered clothing"),
    "Salomon": (["salomon", "xt-6", "xt6"], "salomon", "Salomon", "サロモン", "Salomon XT-6 trail sneakers"),
    "Stone Island": (["stone island", "stoney"], "stone-island", "Stone_Island", "ストーンアイランド", "a Stone Island jacket with the compass badge on the sleeve"),
    "Stüssy": (["stussy", "stüssy"], "stussy", "Stussy", "ステューシー", "Stüssy hoodie with script logo"),
    "Supreme": (["supreme"], "supreme", "Supreme", "シュプリーム", "a Supreme box logo hoodie"),
    "The North Face": (["north face", "tnf", "nuptse"], "the-north-face", "The_North_Face", "ノースフェイス", "The North Face Nuptse puffer jacket"),
    "Timberland": (["timberland"], "timberland", "Timberland", "ティンバーランド", "wheat Timberland boots"),
    "Undercover": (["undercover"], "undercover", "Undercover", "アンダーカバー", "Undercover Jun Takahashi clothing"),
    "Vans": (["vans"], "vans", "Vans", "バンズ", "Vans skate shoes with side stripe"),
    "Visvim": (["visvim"], "visvim", "Visvim", "ビズビム", "Visvim FBT moccasins"),
    "Vivienne Westwood": (["vivienne westwood", "westwood"], "vivienne-westwood", "Vivienne_Westwood", "ヴィヴィアンウエストウッド", "Vivienne Westwood orb logo"),
    "Yeezy": (["yeezy"], "yeezy", "Yeezy", "イージー", "Adidas Yeezy Boost 350 knit sneakers"),
    "Yohji Yamamoto": (["yohji", "y-3", "y3"], "yohji-yamamoto", "Yohji_Yamamoto", "ヨウジヤマモト", "Yohji Yamamoto black draped avant-garde clothing"),
    "Junya Watanabe": (["junya"], "junya-watanabe", "Junya_Watanabe", "ジュンヤワタナベ", "Junya Watanabe patchwork clothing"),
    "Needles": (["needles"], "needles", "Needles", "ニードルス", "Needles track pants with butterfly embroidery"),
    "Kith": (["kith"], "kith", "Kith", "キス", "Kith box logo hoodie"),
    "Lemaire": (["lemaire"], "lemaire", "Lemaire", "ルメール", "Lemaire minimalist clothing"),
    "Jil Sander": (["jil sander"], "jil-sander", "Jil_Sander", "ジルサンダー", "Jil Sander minimalist clothing"),
    "Hysteric Glamour": (["hysteric glamour"], "hysteric-glamour", "Hysteric_Glamour", "ヒステリックグラマー", "Hysteric Glamour girl graphic print"),
    "Number (N)ine": (["number nine", "number (n)ine"], "number-n-ine", "Number_(N)ine", "ナンバーナイン", "Number (N)ine grunge clothing"),
    "Chanel": (["chanel"], "chanel", "Chanel", "シャネル", "Chanel interlocking CC quilted"),
    "Versace": (["versace"], "versace", "Versace", "ヴェルサーチ", "Versace baroque print"),
    "Givenchy": (["givenchy"], "givenchy", "Givenchy", "ジバンシィ", "Givenchy logo clothing"),
    "Valentino": (["valentino"], "valentino", "Valentino", "ヴァレンティノ", "Valentino rockstud"),
    "Diesel": (["diesel"], "diesel", "Diesel", "ディーゼル", "Diesel oval D logo"),
    "Hellstar": (["hellstar"], "hellstar", "Hellstar", "ヘルスター", "Hellstar graphic hoodie"),
    "Sp5der": (["sp5der", "spider worldwide"], "sp5der", "Sp5der", "スパイダー", "Sp5der web print hoodie"),
}
NO_BRAND_PROMPTS = ["a plain unbranded piece of clothing", "a generic clothing item with no visible logo"]


def _fold(ch):
    d = unicodedata.normalize("NFKD", ch)
    return d[0] if d and d[0].isascii() and not ch.isascii() else ch


def norm(s):
    s = "".join(_fold(c) for c in (s or ""))
    return re.sub(r"\s+", " ", s.lower().replace("’", "'")).strip()


def slugify(name):
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s.replace("'", "")).strip("-")


def posh_slugify(name):
    return re.sub(r"\s+", "_", (name or "").strip())


# BRANDS aliases that name one model or line of the brand: they route to the brand but stay in the search words
MODEL_ALIASES = frozenset(("samba", "gazelle", "superstar", "chuck taylor", "jordan", "air force", "dunk", "air max", "geobasket",
                           "ramones", "drkshdw", "xt-6", "xt6", "nuptse", "y-3", "y3", "homme plisse", "pleats please", "rrl", "mm6",
                           "essentials"))
_ALIAS = sorted(((norm(a), b) for b, v in BRANDS.items() for a in [b] + v[0]), key=lambda x: -len(x[0]))


def find_brand(text):
    """Known brand named in free text (longest alias first, word-bounded). Returns brand key or None."""
    t = " " + re.sub(r"[^\w'&().\- ]+", " ", norm(text)) + " "
    for a, b in _ALIAS:
        if re.search(r"(?<![\w])" + re.escape(a) + r"(?![\w])", t):
            return b
    return None


def find_category(text):
    t = norm(text)
    best = None
    for k, v in CATEGORIES.items():
        for w in {k, v[1]} | {p.replace("a pair of ", "").replace("an ", "").replace("a ", "") for p in v[0]}:
            w = w.strip()
            if w and re.search(r"(?<!\w)" + re.escape(w) + r"s?(?!\w)", t) and (best is None or len(w) > best[1]):
                best = (k, len(w))
    # common single words
    if best is None:
        for word, k in (("coat", "overcoat"), ("sneaker", "low-top sneakers"), ("shoe", "low-top sneakers"),
                        ("boot", "combat boots"), ("pants", "trousers"), ("tee", "t-shirt"), ("shirt", "button-up shirt"),
                        ("bag", "crossbody bag"), ("puffer", "puffer jacket"), ("parka", "down parka"), ("jumper", "knit sweater")):
            if re.search(r"(?<!\w)" + word + r"s?(?!\w)", t):
                return k
        return None
    return best[0]


def resolve_brand(name):
    """Brand routing for any brand string: curated map first, else a best-guess slug."""
    if not name:
        return None
    k = find_brand(name) or (name if name in BRANDS else None)
    if k:
        al, g, p, jp, _ = BRANDS[k]
        return {"brand": k, "grailed": g, "poshmark": p, "jp": jp, "known": True}
    clean = re.sub(r"\s+", " ", name).strip()[:40]
    return {"brand": clean, "grailed": slugify(clean), "poshmark": posh_slugify(clean), "jp": clean, "known": False}


def label_prompts():
    """(group, label, prompts) for every label; consumed by the offline embedding builder."""
    out = []
    for k, v in CATEGORIES.items():
        out.append(("category", k, [f"a photo of {p}" for p in v[0]] + [f"a product photo of {p}" for p in v[0]]))
    for k, v in COLORS.items():
        out.append(("color", k, [f"a photo of {p}" for p in v[0]]))
    for k, v in STYLES.items():
        out.append(("style", k, [f"a photo of {p}" for p in v[0]]))
    for k, v in BRANDS.items():
        out.append(("brand", k, [f"a photo of {v[4]}", f"a photo of {k} clothing"]))
    out.append(("brand", "", [f"a photo of {p}" for p in NO_BRAND_PROMPTS]))
    return out
