"""Starter fashion watches (designer + streetwear). Edit or delete them in the UI.
Each watch: Grailed designer/category pages + Poshmark brand search (+ 2nd Street USA)
build the US comp pool; Yahoo! Auctions Japan / Rakuma (JP), Bunjang Global (KR) and VSP
Consignment (CA) items are scored against it as imports with landed cost."""
SEEDS = [
    {"name": "Maison Margiela GAT (Replica sneakers)", "niche": "footwear", "query": "gat",
     "must_include": "gat|german army|ジャーマン", "exclude": "mm6, エムエムシックス, bw sport, bundeswehr, vintage german army", "resell_platform": "grailed", "retail": 595,
     "sizes": "", "ship_out": 14, "min_discount": 0.25, "min_profit": 40,
     "sources": {"grailed": {"paths": ["maison-margiela/footwear"]},
                 "poshmark": {"brand": "Maison_Margiela", "query": "gat"},
                 "yahoojp": {"query": "マルジェラ ジャーマントレーナー"}}},
    {"name": "Rick Owens Geobasket", "niche": "footwear", "query": "geobasket",
     "must_include": "geobasket|ジオバスケット", "exclude": "", "resell_platform": "grailed", "retail": 1300,
     "sizes": "", "ship_out": 16, "min_discount": 0.25, "min_profit": 60,
     "sources": {"grailed": {"paths": ["rick-owens/footwear"]},
                 "poshmark": {"brand": "Rick_Owens", "query": "geobasket"},
                 "yahoojp": {"query": "リックオウエンス ジオバスケット"}}},
    {"name": "Arc'teryx Alpha SV jacket", "niche": "outerwear", "query": "alpha sv",
     "must_include": "alpha sv|alpha-sv|alphasv|アルファsv|アルファ sv", "retail": 900,
     "exclude": "pants, bib, vest, kids, glove, グローブ, hat, beanie, women, 同素材",
     "resell_platform": "grailed", "sizes": "", "ship_out": 16, "min_discount": 0.25, "min_profit": 60,
     "sources": {"grailed": {"paths": ["arcteryx/outerwear"]},
                 "poshmark": {"brand": "Arc'teryx", "query": "alpha sv"},
                 "yahoojp": {"query": "アークテリクス アルファSV"}}},
    {"name": "Rick Owens DRKSHDW Ramones", "niche": "footwear", "query": "ramones",
     "must_include": "ramone|ラモーンズ", "exclude": "", "resell_platform": "grailed",
     "ship_out": 14, "min_discount": 0.25, "min_profit": 40,
     "sources": {"grailed": {"paths": ["rick-owens-drkshdw/footwear", "rick-owens/footwear"]},
                 "poshmark": {"brand": "Rick_Owens", "query": "ramones"},
                 "yahoojp": {"query": "リックオウエンス ラモーンズ"}}},
    {"name": "Stone Island Shadow Project / Ghost", "niche": "outerwear", "query": "shadow project",
     "must_include": "shadow|ghost|シャドウ|ゴースト", "exclude": "", "resell_platform": "grailed",
     "ship_out": 14, "min_discount": 0.3, "min_profit": 50,
     "sources": {"grailed": {"paths": ["stone-island/outerwear"]},
                 "poshmark": {"brand": "Stone_Island", "query": "shadow project"},
                 "yahoojp": {"query": "ストーンアイランド シャドウプロジェクト"}}},
    {"name": "Bottega Veneta coats", "niche": "outerwear", "query": "coat",
     "must_include": "coat|jacket|parka|blouson", "exclude": "bag, wallet", "resell_platform": "grailed",
     "ship_out": 18, "min_discount": 0.3, "min_profit": 150,
     "sources": {"grailed": {"paths": ["bottega-veneta/outerwear"]},
                 "poshmark": {"brand": "Bottega_Veneta", "query": "coat"},
                 "yahoojp": {"query": "ボッテガヴェネタ コート"}}},
    # v2 (2026-12-11): broader minimalist-designer + streetwear coverage.
    {"name": "Prada America's Cup sneakers", "niche": "footwear", "query": "americas cup", "retail": 1100,
     "must_include": "america|アメリカズ", "exclude": "kids, box only", "resell_platform": "grailed",
     "ship_out": 16, "min_discount": 0.3, "min_profit": 60, "interval_min": 60,
     "sources": {"grailed": {"paths": ["prada/footwear"]},
                 "poshmark": {"brand": "Prada", "query": "americas cup"},
                 "yahoojp": {"query": "プラダ アメリカズカップ"}}},
    {"name": "Acne Studios leather jackets", "niche": "outerwear", "query": "leather jacket", "retail": 2200,
     "must_include": "leather|レザー|ライダース", "exclude": "faux, vegan, bag, wallet, gloves", "resell_platform": "grailed",
     "ship_out": 18, "min_discount": 0.3, "min_profit": 100, "interval_min": 60,
     "sources": {"grailed": {"paths": ["acne-studios/outerwear"]},
                 "poshmark": {"brand": "Acne_Studios", "query": "leather jacket"},
                 "yahoojp": {"query": "アクネストゥディオズ レザージャケット"}}},
    {"name": "Stüssy hoodies", "niche": "tops", "query": "hoodie", "retail": 130,
     "must_include": "hoodie|hooded|パーカー|フーディ", "exclude": "kids, women", "resell_platform": "grailed",
     "ship_out": 10, "min_discount": 0.3, "min_profit": 20, "interval_min": 60,
     "sources": {"grailed": {"paths": ["stussy/tops"]},
                 "poshmark": {"brand": "Stussy", "query": "hoodie"},
                 "yahoojp": {"query": "ステューシー パーカー"}}},
    {"name": "Maison Mihara Yasuhiro sneakers", "niche": "footwear", "query": "sneakers", "retail": 600,
     "must_include": "peterson|blakey|hank|wayne|baker|original sole|sneaker|スニーカー|ピーターソン|ブレイキー",
     "exclude": "kids", "resell_platform": "grailed", "ship_out": 16, "min_discount": 0.3, "min_profit": 40, "interval_min": 60,
     "sources": {"grailed": {"paths": ["maison-mihara-yasuhiro/footwear"]},
                 "yahoojp": {"query": "ミハラヤスヒロ スニーカー"}}},
    {"name": "Carhartt WIP Detroit jacket", "niche": "outerwear", "query": "detroit", "retail": 230,
     "must_include": "detroit|デトロイト", "exclude": "kids, vest", "resell_platform": "grailed",
     "ship_out": 14, "min_discount": 0.3, "min_profit": 25, "interval_min": 60,
     "sources": {"grailed": {"paths": ["carhartt-wip/outerwear"]},
                 "poshmark": {"brand": "Carhartt_WIP", "query": "detroit jacket"},
                 "yahoojp": {"query": "カーハート デトロイトジャケット"}}},
    {"name": "Yohji Yamamoto Pour Homme coats & jackets", "niche": "outerwear", "query": "coat", "retail": 2000,
     "must_include": "coat|jacket|blazer|コート|ジャケット", "exclude": "y-3, y3, adidas, kids", "resell_platform": "grailed",
     "ship_out": 18, "min_discount": 0.3, "min_profit": 100, "interval_min": 60,
     "sources": {"grailed": {"paths": ["yohji-yamamoto/outerwear"]},
                 "poshmark": {"brand": "Yohji_Yamamoto", "query": "coat"},
                 "yahoojp": {"query": "ヨウジヤマモト プールオム コート"}}},
]
# v3 (2026-12-11): new marketplaces. Search-based sources get a `brand` regex (title must
# name the brand in English, Japanese or Korean) because, unlike Grailed/Poshmark brand
# pages, keyword search returns other brands too. `must` = extra must_include terms so
# Korean/Japanese titles can pass the item filter.
_B = {"margiela": "margiela|マルジェラ|마르지엘라", "rick": "rick ?owens|drkshdw|リック ?オウエンス|릭 ?오웬스",
      "arc": "arc'?teryx|アークテリクス|아크테릭스", "stone": "stone ?island|ストーンアイランド|스톤 ?아일랜드",
      "bottega": "bottega|ボッテガ|보테가", "prada": "prada|プラダ|프라다", "acne": "acne|アクネ|아크네",
      "stussy": "st[uü]ssy|ステューシー|스투시", "mihara": "mihara|ミハラ|미하라", "carhartt": "carhartt|カーハート|칼하트",
      "yohji": "yohji|ヨウジ|요지"}


def _v3(brand, en, kr, must, vsp=False, rakuma=None):
    src = {"secondstreet": {"query": en, "brand": _B[brand]},
           "bunjang": {"query": kr, "brand": _B[brand]}}
    if rakuma is not False:
        src["rakuma"] = {"query": rakuma, "brand": _B[brand]}
    if vsp:
        src["vsp"] = {"query": en, "brand": _B[brand]}
    return {"sources": src, "must": must}


MARKETPLACES_V3 = {
    "Maison Margiela GAT (Replica sneakers)": _v3("margiela", "margiela sneakers", "마르지엘라 독일군", "독일군"),
    "Rick Owens Geobasket": _v3("rick", "rick owens sneakers", "릭오웬스 지오바스켓", "지오바스켓"),
    "Arc'teryx Alpha SV jacket": _v3("arc", "arcteryx jacket", "아크테릭스 알파sv", "알파sv|알파 sv"),
    "Rick Owens DRKSHDW Ramones": _v3("rick", "rick owens drkshdw sneakers", "릭오웬스 라몬즈", "라몬즈|라몬"),
    "Stone Island Shadow Project / Ghost": _v3("stone", "stone island jacket", "스톤아일랜드 쉐도우", "쉐도우|섀도우|고스트"),
    "Bottega Veneta coats": _v3("bottega", "bottega veneta coat", "보테가베네타 코트", "コート|ジャケット|코트|자켓|재킷", vsp=True),
    "Prada America's Cup sneakers": _v3("prada", "prada sneakers", "프라다 아메리카컵", "아메리카"),
    "Acne Studios leather jackets": _v3("acne", "acne studios leather jacket", "아크네 레더자켓", "레더|가죽", vsp=True),
    "Stüssy hoodies": _v3("stussy", "stussy hoodie", "스투시 후드", "후드|후디", vsp=True),
    "Maison Mihara Yasuhiro sneakers": _v3("mihara", "mihara yasuhiro", "미하라야스히로 스니커즈", "스니커즈|피터슨|블레이키|운동화"),
    "Carhartt WIP Detroit jacket": _v3("carhartt", "carhartt detroit jacket", "칼하트 디트로이트", "디트로이트"),
    "Yohji Yamamoto Pour Homme coats & jackets": _v3("yohji", "yohji yamamoto coat", "요지야마모토 코트", "코트|자켓|재킷|블레이저", vsp=True),
}


def _merge_v3(w, add):
    """New sources (never overwrites one already configured) + extra must_include terms."""
    src = dict(w.get("sources") or {})
    for k, v in add["sources"].items():
        if k == "rakuma" and not v.get("query"):
            yj = (src.get("yahoojp") or {}).get("query")
            if not yj:
                continue
            v = {**v, "query": yj}
        src.setdefault(k, v)
    terms = [t for t in (w.get("must_include") or "").split("|") if t]
    terms += [t for t in add["must"].split("|") if t and t not in terms]
    return src, "|".join(terms)


for _s in SEEDS:
    if _s["name"] in MARKETPLACES_V3:
        _s["sources"], _s["must_include"] = _merge_v3(_s, MARKETPLACES_V3[_s["name"]])

# v5: eBay (official Browse API) once free keys are set. English brand + item query, brand regex on the title.
EBAY_V5 = {
    "Maison Margiela GAT (Replica sneakers)": ("maison margiela replica gat", "margiela"),
    "Rick Owens Geobasket": ("rick owens geobasket", "rick"),
    "Arc'teryx Alpha SV jacket": ("arcteryx alpha sv jacket", "arc"),
    "Rick Owens DRKSHDW Ramones": ("rick owens drkshdw ramones", "rick"),
    "Stone Island Shadow Project / Ghost": ("stone island shadow project", "stone"),
    "Bottega Veneta coats": ("bottega veneta coat", "bottega"),
    "Prada America's Cup sneakers": ("prada americas cup", "prada"),
    "Acne Studios leather jackets": ("acne studios leather jacket", "acne"),
    "Stüssy hoodies": ("stussy hoodie", "stussy"),
    "Maison Mihara Yasuhiro sneakers": ("maison mihara yasuhiro", "mihara"),
    "Carhartt WIP Detroit jacket": ("carhartt detroit jacket", "carhartt"),
    "Yohji Yamamoto Pour Homme coats & jackets": ("yohji yamamoto pour homme", "yohji"),
}


# v6: Kindal + TreFac Style take each starter watch's Yahoo! Auctions JP words; the English-language shops only join
# watches for brands they actually carry, so the poller doesn't ask them for nothing.
SHOPS_V6 = {
    "Maison Margiela GAT (Replica sneakers)": ("margiela", "maison margiela sneakers", ("archivereloaded",)),
    "Rick Owens Geobasket": ("rick", "rick owens geobasket", ("archivereloaded",)),
    "Arc'teryx Alpha SV jacket": ("arc", "arcteryx jacket", ("marrkt",)),
    "Rick Owens DRKSHDW Ramones": ("rick", "rick owens ramones", ("archivereloaded",)),
    "Stone Island Shadow Project / Ghost": ("stone", "stone island jacket", ("marrkt",)),
    "Bottega Veneta coats": ("bottega", "", ()),
    "Prada America's Cup sneakers": ("prada", "", ()),
    "Acne Studios leather jackets": ("acne", "", ()),
    "Stüssy hoodies": ("stussy", "", ()),
    "Maison Mihara Yasuhiro sneakers": ("mihara", "", ()),
    "Carhartt WIP Detroit jacket": ("carhartt", "", ()),
    "Yohji Yamamoto Pour Homme coats & jackets": ("yohji", "yohji yamamoto", ("archivereloaded",)),
}


def shop_sources(w):
    """The v6 shop sources for a starter watch ({} for any other watch)."""
    brand, en, shops = SHOPS_V6.get(w["name"], ("", "", ()))
    if not brand:
        return {}
    out = {k: {"query": en, "brand": _B[brand]} for k in shops}
    jp = ((w.get("sources") or {}).get("yahoojp") or {}).get("query")
    if jp:
        out.update({k: {"query": jp, "brand": _B[brand]} for k in ("kindal", "trefac")})
    return out


for _s in SEEDS:
    _s["sources"] = {**shop_sources(_s), **_s["sources"]}


def own_shop_sources(w):
    """v7: the shop sources for a watch someone made on the site, from the words it already uses (its VSP search has the
    English words and brand, its Yahoo! Auctions JP search the Japanese ones), like the watch form does for a new watch."""
    src = w.get("sources") or {}
    en, brand = (src.get("vsp") or {}).get("query"), (src.get("vsp") or {}).get("brand")
    if not (en and brand):
        return {}
    out = {"marrkt": {"query": en, "brand": brand}}
    if "golden goose" not in en.lower():                 # Archive Reloaded doesn't carry it
        out["archivereloaded"] = {"query": en, "brand": brand}
    jp = (src.get("yahoojp") or {}).get("query")
    if jp:
        out.update({k: {"query": jp, "brand": brand} for k in ("kindal", "trefac")})
    return out


def ebay_source(name):
    q = EBAY_V5.get(name)
    return {"query": q[0], "brand": _B[q[1]]} if q else None


# Starter watches that were paused in v1 and are switched on once by the v2 migration.
ENABLE_V2 = ["Rick Owens DRKSHDW Ramones", "Stone Island Shadow Project / Ghost", "Bottega Veneta coats"]


def _backfill_jp(w, seed_w):
    """Add the Yahoo! Auctions JP + Rakuma sources (and the Japanese item terms they need) that the starter watch has in
    SEEDS but an older database row never got: the v1 Stone Island and Bottega Veneta watches were created without them and
    the seed list is only applied once per watch name. Existing sources are never overwritten. -> (sources, must_include) or None."""
    src = dict(w.get("sources") or {})
    new = [k for k in ("yahoojp", "rakuma") if k not in src and k in seed_w["sources"]]
    if not new:
        return None
    for k in new:
        src[k] = seed_w["sources"][k]
    terms = [t for t in (w.get("must_include") or "").split("|") if t]
    terms += [t for t in seed_w["must_include"].split("|") if t and t not in terms]
    return src, "|".join(terms)[:200]


def seed(db):
    """Idempotent: adds each starter watch once (by name; never duplicates one that already
    exists and never re-adds one an admin deleted after it was seeded), then runs the one-off
    v2 migration that switches the formerly paused starters on. Returns the number added."""
    import json
    existing = {w["name"] for w in db.get_watches()}
    applied = set(json.loads(db.get_setting("seeds_applied") or "[]"))
    added = 0
    for s in SEEDS:
        if s["name"] in applied:
            continue
        if s["name"] not in existing:
            db.save_watch(s)
            added += 1
        applied.add(s["name"])
    db.set_setting("seeds_applied", json.dumps(sorted(applied)))
    if db.get_setting("seeds_v2_enabled") != "1":
        with db.conn() as c:
            for name in ENABLE_V2:
                c.execute("UPDATE watches SET enabled=1 WHERE name=?", (name,))
        db.set_setting("seeds_v2_enabled", "1")
    if db.get_setting("seeds_v3_marketplaces") != "1":
        for w in db.get_watches():
            add = MARKETPLACES_V3.get(w["name"])
            if add:
                src, must = _merge_v3(w, add)
                db.save_watch({"sources": src, "must_include": must[:200]}, w["id"])
        db.set_setting("seeds_v3_marketplaces", "1")
    if db.get_setting("seeds_v4_jp_sources") != "1":
        by_name = {s["name"]: s for s in SEEDS}
        for w in db.get_watches():
            fix = _backfill_jp(w, by_name[w["name"]]) if w["name"] in by_name else None
            if fix:
                db.save_watch({"sources": fix[0], "must_include": fix[1]}, w["id"])
        db.set_setting("seeds_v4_jp_sources", "1")
    if db.get_setting("seeds_v6_shops") != "1":
        for w in db.get_watches():
            src = dict(w.get("sources") or {})
            new = {k: v for k, v in shop_sources(w).items() if k not in src}
            if new:
                db.save_watch({"sources": {**src, **new}}, w["id"])
        db.set_setting("seeds_v6_shops", "1")
    if db.get_setting("seeds_v7_own_watches") != "1":
        starters, todo = {s["name"] for s in SEEDS}, []
        for w in db.get_watches():
            src = dict(w.get("sources") or {})
            new = {} if w["name"] in starters else {k: v for k, v in own_shop_sources(w).items() if k not in src}
            if new:
                todo.append((w["id"], src, new))
        # what each watch scanned before, so it can be put back; written first and never replaced by a re-run
        if not db.get_setting("own_watch_sources_before_v7"):
            db.set_setting("own_watch_sources_before_v7", json.dumps({str(i): src for i, src, _ in todo}, ensure_ascii=False))
        for i, src, new in todo:
            db.save_watch({"sources": {**src, **new}}, i)
        db.set_setting("seeds_v7_own_watches", "1")
    add_ebay(db)
    add_ebay_intl(db)
    return added


def add_ebay(db):
    """Once, after the eBay keys first appear: give each starter watch its eBay search (never overwrites an existing
    eBay source; watches an admin deleted stay deleted). Without keys nothing is recorded, so it runs on the next boot
    that has them."""
    from .sources import ebay_enabled
    if not ebay_enabled() or db.get_setting("seeds_v5_ebay") == "1":
        return 0
    n = 0
    for w in db.get_watches():
        src = dict(w.get("sources") or {})
        e = ebay_source(w["name"])
        if e and "ebay" not in src:
            src["ebay"] = e
            db.save_watch({"sources": src}, w["id"])
            n += 1
    db.set_setting("seeds_v5_ebay", "1")
    return n


def add_ebay_intl(db):
    """Once, with keys set: every watch that searches eBay US also searches eBay UK / DE / FR / IT with the same query
    and brand filter (never overwrites an existing ebay_intl source)."""
    from .sources import ebay_enabled
    if not ebay_enabled() or db.get_setting("seeds_v6_ebay_intl") == "1":
        return 0
    n = 0
    for w in db.get_watches():
        src = dict(w.get("sources") or {})
        e = src.get("ebay")
        if e and e.get("query") and "ebay_intl" not in src:
            src["ebay_intl"] = {k: e[k] for k in ("query", "brand") if e.get(k)}
            db.save_watch({"sources": src}, w["id"])
            n += 1
    db.set_setting("seeds_v6_ebay_intl", "1")
    return n
