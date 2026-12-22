"""Column sorting for the deal tables (feed, watch pages, feed.json)."""
from urllib.parse import urlencode

from . import auctions

# key -> (header label, default direction on first click)
COLUMNS = {
    "price": ("Price", "asc"),
    "resale": ("Est. resale (comps)", "desc"),
    "under": ("Under", "desc"),
    "net": ("Net flip", "desc"),
    "authenticity": ("Authenticity", "desc"),
    "score": ("Score", "desc"),
    "ends": ("Ending soon", "asc"),   # live auctions by time left; everything else (and ended auctions) last
}


# Image-search results (/search, /api/search): same UX, different columns.
SEARCH_COLUMNS = {
    "sim": ("Match", "desc"),
    "price": ("Price", "asc"),
    "auth_score": ("Authenticity", "desc"),
    "platform": ("Marketplace", "asc"),
    "ends": ("Ending soon", "asc"),
}
SEARCH_ALIASES = {"match": "sim", "similarity": "sim", "authenticity": "auth_score", "auth": "auth_score",
                  "marketplace": "platform", "ending": "ends", "ending_soon": "ends", "time_left": "ends"}
ALIASES = {"ending": "ends", "ending_soon": "ends", "time_left": "ends"}


def parse(args, columns=COLUMNS):
    """Return (key, dir) from query args; (None, None) when no/unknown sort is requested."""
    key = (args.get("sort") or "").strip().lower()
    key = (SEARCH_ALIASES if columns is SEARCH_COLUMNS else ALIASES).get(key, key)
    if key not in columns:
        return None, None
    d = (args.get("dir") or "").strip().lower()
    if d not in ("asc", "desc"):
        d = columns[key][1]
    return key, d


def parse_search(args):
    """(key, dir) for image-search results; defaults to best match first."""
    key, d = parse(args, SEARCH_COLUMNS)
    return (key, d) if key else ("sim", "desc")


def search_value(row, key):
    if key == "ends":
        return auctions.ends_value(row)
    if key == "platform":
        return (row.get("platform") or "").strip().lower() or None
    if key == "sim" and row.get("best") is not None:      # typed search: match tier, then lowest delivered price
        return _num(row["best"])
    return _num(row.get({"sim": "sim", "price": "price", "auth_score": "auth_score"}.get(key, key)))


def sort_search(rows, key, direction):
    """Stable sort of image-search results; rows with a missing value (e.g. live results not yet
    assessed have no authenticity score) always go last. Ties keep best-match order."""
    rows = sorted(rows, key=lambda r: -(search_value(r, "sim") or 0))
    if key not in SEARCH_COLUMNS:
        return rows
    present = [r for r in rows if search_value(r, key) is not None]
    missing = [r for r in rows if search_value(r, key) is None]
    present.sort(key=lambda r: search_value(r, key), reverse=(direction == "desc"))
    return present + missing


def door_price(row):
    """Price plus the estimated shipping, fees and duty of an import (row['ship'], see shipping.py): what the site shows."""
    p = _num(row.get("price"))
    return None if p is None else p + (_num((row.get("ship") or {}).get("total")) or 0)


def cheapest_match(rows):
    """Default order of a text search: good matches (row['tier']) before loose ones, lowest delivered price first in each."""
    return sorted(rows, key=lambda r: (-(r.get("tier") or 0), door_price(r) is None, door_price(r) or 0))


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f  # NaN -> missing


def value(row, key):
    m = row.get("math") or {}
    if key == "price":
        return _num(row.get("price"))
    if key == "resale":
        return _num(m.get("market"))
    if key == "under":
        return _num(m.get("discount"))
    if key == "net":
        return _num(m.get("net_profit"))
    if key == "authenticity":
        return _num(row.get("auth_score"))
    if key == "score":
        return _num(row.get("score"))
    if key == "ends":
        return auctions.ends_value(row)
    return None


def sort_rows(rows, key, direction):
    """Stable sort by key; rows with missing/None values always go last."""
    rows = list(rows)
    if key not in COLUMNS:
        return rows
    present = [r for r in rows if value(r, key) is not None]
    missing = [r for r in rows if value(r, key) is None]
    present.sort(key=lambda r: value(r, key), reverse=(direction == "desc"))
    return present + missing


def header(key, cur_key, cur_dir, path, args, label=None, columns=COLUMNS):
    """Dict describing a sortable header: link (other params preserved), arrow, active flag."""
    label = label or columns[key][0]
    active = key == cur_key
    if active:
        nxt = "desc" if cur_dir == "asc" else "asc"
    else:
        nxt = columns[key][1]
    params = [(k, v) for k, v in args.items(multi=True) if k not in ("sort", "dir")] if hasattr(args, "items") else []
    params += [("sort", key), ("dir", nxt)]
    arrow = ("▲" if cur_dir == "asc" else "▼") if active else ""
    return {"label": label, "href": f"{path}?{urlencode(params)}", "arrow": arrow, "active": active,
            "dir": cur_dir if active else None, "next_dir": nxt}
