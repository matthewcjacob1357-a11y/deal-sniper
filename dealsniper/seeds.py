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
    {"name": "Rick Owens DRKSHDW Ramones", "niche": "footwear", "query": "ramones", "enabled": 0,
     "must_include": "ramone|ラモーンズ", "exclude": "", "resell_platform": "grailed",
     "ship_out": 14, "min_discount": 0.25, "min_profit": 40,
     "sources": {"grailed": {"paths": ["rick-owens-drkshdw/footwear", "rick-owens/footwear"]},
                 "poshmark": {"brand": "Rick_Owens", "query": "ramones"},
                 "yahoojp": {"query": "リックオウエンス ラモーンズ"}}},
    {"name": "Stone Island Shadow Project / Ghost", "niche": "outerwear", "query": "shadow project", "enabled": 0,
     "must_include": "shadow|ghost", "exclude": "", "resell_platform": "grailed",
     "ship_out": 14, "min_discount": 0.3, "min_profit": 50,
     "sources": {"grailed": {"paths": ["stone-island/outerwear"]},
                 "poshmark": {"brand": "Stone_Island", "query": "shadow project"}}},
    {"name": "Bottega Veneta coats", "niche": "outerwear", "query": "coat", "enabled": 0,
     "must_include": "coat|jacket|parka|blouson", "exclude": "bag, wallet", "resell_platform": "grailed",
     "ship_out": 18, "min_discount": 0.3, "min_profit": 150,
     "sources": {"grailed": {"paths": ["bottega-veneta/outerwear"]},
                 "poshmark": {"brand": "Bottega_Veneta", "query": "coat"}}},
]


def seed(db):
    if db.get_watches():
        return 0
    for s in SEEDS:
        db.save_watch(s)
    return len(SEEDS)
