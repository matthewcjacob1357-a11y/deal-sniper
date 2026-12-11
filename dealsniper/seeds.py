"""Starter fashion watches (designer + streetwear). Edit or delete them in the UI.
Each watch: Grailed designer/category pages + Poshmark brand search build the US
comp pool; Yahoo! Auctions Japan buy-now items are scored against it as imports."""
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
     "must_include": "shadow|ghost", "exclude": "", "resell_platform": "grailed",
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
# Starter watches that were paused in v1 and are switched on once by the v2 migration.
ENABLE_V2 = ["Rick Owens DRKSHDW Ramones", "Stone Island Shadow Project / Ghost", "Bottega Veneta coats"]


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
    return added
