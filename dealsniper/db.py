import json, os, sqlite3, time

PATH = os.environ.get("DS_DB", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "dealsniper.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, niche TEXT, query TEXT,
  must_include TEXT, exclude TEXT, sources TEXT, resell_platform TEXT DEFAULT 'ebay',
  ship_out REAL DEFAULT 15, default_ship_in REAL DEFAULT 15, market_override REAL,
  min_discount REAL DEFAULT 0.2, min_profit REAL DEFAULT 25, min_confidence REAL DEFAULT 0.45,
  max_price REAL, sizes TEXT, retail REAL, ask_to_sale REAL DEFAULT 0.85, import_ship REAL DEFAULT 35, import_duty REAL DEFAULT 0.15, interval_min INTEGER DEFAULT 10, enabled INTEGER DEFAULT 1,
  last_scan REAL, last_status TEXT);
CREATE TABLE IF NOT EXISTS listings (
  watch_id INTEGER, id TEXT, platform TEXT, title TEXT, price REAL, shipping REAL,
  condition TEXT, size TEXT, comp INTEGER DEFAULT 1, url TEXT, image TEXT, seller TEXT, location TEXT, listed_at TEXT,
  first_seen REAL, last_seen REAL, ok INTEGER, reason TEXT, last_price REAL,
  score REAL, math TEXT, alerted INTEGER DEFAULT 0,
  PRIMARY KEY (watch_id, id));
CREATE INDEX IF NOT EXISTS ix_listings_score ON listings(watch_id, score DESC);
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY, ts REAL, watch_id INTEGER,
  listing_id TEXT, channel TEXT, status TEXT);
"""


def conn():
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    c = sqlite3.connect(PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init():
    with conn() as c:
        c.executescript(SCHEMA)


def watch_dict(row):
    d = dict(row)
    d["sources"] = json.loads(d.get("sources") or "{}")
    return d


def get_watches(enabled_only=False):
    with conn() as c:
        q = "SELECT * FROM watches" + (" WHERE enabled=1" if enabled_only else "") + " ORDER BY id"
        return [watch_dict(r) for r in c.execute(q)]


def get_watch(wid):
    with conn() as c:
        r = c.execute("SELECT * FROM watches WHERE id=?", (wid,)).fetchone()
        return watch_dict(r) if r else None


FIELDS = ["name", "niche", "query", "must_include", "exclude", "sources", "resell_platform", "ship_out",
          "default_ship_in", "market_override", "min_discount", "min_profit", "min_confidence",
          "max_price", "sizes", "retail", "ask_to_sale", "import_ship", "import_duty", "interval_min", "enabled"]


def save_watch(d, wid=None):
    vals = {k: d.get(k) for k in FIELDS if k in d}
    if isinstance(vals.get("sources"), (dict, list)):
        vals["sources"] = json.dumps(vals["sources"])
    with conn() as c:
        if wid:
            c.execute(f"UPDATE watches SET {', '.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), wid))
            return wid
        cur = c.execute(f"INSERT INTO watches ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})",
                        tuple(vals.values()))
        return cur.lastrowid


def delete_watch(wid):
    with conn() as c:
        c.execute("DELETE FROM watches WHERE id=?", (wid,))
        c.execute("DELETE FROM listings WHERE watch_id=?", (wid,))


def get_setting(k, default=""):
    with conn() as c:
        r = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default


def set_setting(k, v):
    with conn() as c:
        c.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def comp_prices(c, wid, days=30, exclude_id=None):
    since = time.time() - days * 86400
    rows = c.execute("SELECT id, price FROM listings WHERE watch_id=? AND ok=1 AND comp=1 AND last_seen>=?", (wid, since))
    return [r["price"] for r in rows if r["id"] != exclude_id]


def comp_rows(c, wid, days=30):
    since = time.time() - days * 86400
    return [dict(r) for r in c.execute(
        "SELECT id, price, platform FROM listings WHERE watch_id=? AND ok=1 AND comp=1 AND last_seen>=?", (wid, since))]
