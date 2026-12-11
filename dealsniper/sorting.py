"""Column sorting for the deal tables (feed, watch pages, feed.json)."""
from urllib.parse import urlencode

# key -> (header label, default direction on first click)
COLUMNS = {
    "price": ("Price", "asc"),
    "resale": ("Est. resale (comps)", "desc"),
    "under": ("Under", "desc"),
    "net": ("Net flip", "desc"),
    "authenticity": ("Authenticity", "desc"),
    "score": ("Score", "desc"),
}


def parse(args):
    """Return (key, dir) from query args; (None, None) when no/unknown sort is requested."""
    key = (args.get("sort") or "").strip().lower()
    if key not in COLUMNS:
        return None, None
    d = (args.get("dir") or "").strip().lower()
    if d not in ("asc", "desc"):
        d = COLUMNS[key][1]
    return key, d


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


def header(key, cur_key, cur_dir, path, args, label=None):
    """Dict describing a sortable header: link (other params preserved), arrow, active flag."""
    label = label or COLUMNS[key][0]
    active = key == cur_key
    if active:
        nxt = "desc" if cur_dir == "asc" else "asc"
    else:
        nxt = COLUMNS[key][1]
    params = [(k, v) for k, v in args.items(multi=True) if k not in ("sort", "dir")] if hasattr(args, "items") else []
    params += [("sort", key), ("dir", nxt)]
    arrow = ("▲" if cur_dir == "asc" else "▼") if active else ""
    return {"label": label, "href": f"{path}?{urlencode(params)}", "arrow": arrow, "active": active,
            "dir": cur_dir if active else None, "next_dir": nxt}
