"""DB layer: Postgres when DATABASE_URL is set (Neon free tier), else local SQLite.
Callers use `with db.conn() as c: c.execute(sql_with_?_params, args)`; rows are dicts."""
import json, os, sqlite3, threading, time

URL = os.environ.get("DATABASE_URL", "").strip()
IS_PG = URL.startswith("postgres")
PATH = os.environ.get("DS_DB", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "dealsniper.db"))
_local = threading.local()
_init_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
  id {PK}, name TEXT NOT NULL, niche TEXT, query TEXT,
  must_include TEXT, exclude TEXT, sources TEXT, resell_platform TEXT DEFAULT 'grailed',
  ship_out REAL DEFAULT 15, default_ship_in REAL DEFAULT 15, market_override REAL,
  min_discount REAL DEFAULT 0.2, min_profit REAL DEFAULT 25, min_confidence REAL DEFAULT 0.45,
  max_price REAL, sizes TEXT, retail REAL, ask_to_sale REAL DEFAULT 0.85, product_url TEXT,
  import_ship REAL, import_duty REAL DEFAULT 0.15,
  interval_min INTEGER DEFAULT 30, enabled INTEGER DEFAULT 1, created_by TEXT,
  last_scan REAL, last_status TEXT);
CREATE TABLE IF NOT EXISTS listings (
  watch_id INTEGER, id TEXT, platform TEXT, title TEXT, price REAL, shipping REAL,
  condition TEXT, size TEXT, comp INTEGER DEFAULT 1, url TEXT, image TEXT, seller TEXT, location TEXT,
  listed_at TEXT, first_seen REAL, last_seen REAL, ok INTEGER, reason TEXT, last_price REAL,
  score REAL, math TEXT, alerted INTEGER DEFAULT 0,
  auth_score REAL, verdict TEXT, reasons TEXT, ref_sim REAL, gender TEXT,
  PRIMARY KEY (watch_id, id));
CREATE INDEX IF NOT EXISTS ix_listings_score ON listings(watch_id, score);
CREATE INDEX IF NOT EXISTS ix_listings_url ON listings(url);
CREATE TABLE IF NOT EXISTS images (
  url TEXT PRIMARY KEY, phash TEXT, dhash TEXT, color TEXT, studio REAL, qc REAL, aspect REAL,
  emb {BLOB}, thumb {BLOB}, fetched_at REAL, error TEXT);
CREATE TABLE IF NOT EXISTS photo_index (
  phash TEXT, platform TEXT, seller TEXT, listing_id TEXT, image_url TEXT, seen_at REAL,
  PRIMARY KEY (listing_id, image_url));
CREATE INDEX IF NOT EXISTS ix_photo_phash ON photo_index(phash);
CREATE TABLE IF NOT EXISTS refs (
  id {PK}, watch_id INTEGER, source TEXT, image_url TEXT, phash TEXT, color TEXT, emb {BLOB}, thumb {BLOB},
  created_at REAL);
CREATE TABLE IF NOT EXISTS search_refs (
  token TEXT PRIMARY KEY, image_url TEXT, phash TEXT, dhash TEXT, color TEXT, emb {BLOB}, thumb {BLOB}, created_at REAL);
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS translations (src TEXT PRIMARY KEY, en TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (id {PK}, ts REAL, watch_id INTEGER, listing_id TEXT, channel TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS rate_events (id {PK}, rkey TEXT NOT NULL, kind TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS email_items (id TEXT PRIMARY KEY, platform TEXT, data TEXT, received_at REAL);
CREATE TABLE IF NOT EXISTS email_log (
  id TEXT PRIMARY KEY, platform TEXT, subject TEXT, received_at REAL, found INTEGER, unpriced INTEGER);
CREATE INDEX IF NOT EXISTS ix_rate ON rate_events(rkey, kind, at);
"""


def _adapt(v):
    """Same Python types on both backends: bools -> 0/1 (INTEGER columns), numpy scalars -> Python."""
    if isinstance(v, bool):
        return int(v)
    if hasattr(v, "item") and not isinstance(v, (bytes, bytearray, memoryview)):
        try:
            return v.item()
        except (TypeError, ValueError):
            return v
    return v


class Conn:
    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, params=()):
        params = tuple(_adapt(p) for p in params)
        if IS_PG:
            sql = sql.replace("?", "%s")
        return _Cur(self.raw.execute(sql, params))

    def executescript(self, script):
        for stmt in [s.strip() for s in script.split(";") if s.strip()]:
            self.raw.execute(stmt)

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        if not IS_PG:
            if et:
                self.raw.rollback()
            else:
                self.raw.commit()
        return False


class _Cur:
    def __init__(self, cur):
        self.cur = cur

    def _fix(self, r):
        if r is None:
            return None
        d = dict(r)
        for k, v in d.items():
            if isinstance(v, memoryview):
                d[k] = v.tobytes()
        return d

    def fetchone(self):
        return self._fix(self.cur.fetchone())

    def fetchall(self):
        return [self._fix(r) for r in self.cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())

    @property
    def lastrowid(self):
        return self.cur.lastrowid


def _raw():
    c = getattr(_local, "c", None)
    key = URL if IS_PG else PATH
    if c is not None and getattr(_local, "key", None) == key:
        if IS_PG and c.closed:
            c = None
        else:
            return c
    if IS_PG:
        import psycopg
        from psycopg.rows import dict_row
        c = psycopg.connect(URL, autocommit=True, row_factory=dict_row, connect_timeout=15, prepare_threshold=None)
    else:
        os.makedirs(os.path.dirname(PATH), exist_ok=True)
        c = sqlite3.connect(PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
    _local.c, _local.key = c, key
    return c


def conn():
    try:
        r = _raw()
        if IS_PG:
            r.execute("SELECT 1")
    except Exception:
        _local.c = None
        r = _raw()
    return Conn(r)


def schema():
    pk = "SERIAL PRIMARY KEY" if IS_PG else "INTEGER PRIMARY KEY"
    blob = "BYTEA" if IS_PG else "BLOB"
    return SCHEMA.replace("{PK}", pk).replace("{BLOB}", blob).replace(" REAL", " DOUBLE PRECISION" if IS_PG else " REAL")


def init():
    with _init_lock, conn() as c:
        c.executescript(schema())
        _migrate(c)


def _migrate(c):
    """Columns added after the first deploy (CREATE TABLE IF NOT EXISTS never alters an existing table)."""
    for col, decl in (("gender", "TEXT"), ("title_en", "TEXT DEFAULT ''"), ("auction", "TEXT"),
                      ("ends_at", "REAL"), ("gone", "TEXT"), ("gone_at", "REAL"), ("checked_at", "REAL")):
        decl = decl.replace("REAL", "DOUBLE PRECISION") if IS_PG else decl
        if IS_PG:
            c.execute(f"ALTER TABLE listings ADD COLUMN IF NOT EXISTS {col} {decl}")
        elif not any(r["name"] == col for r in c.execute("PRAGMA table_info(listings)").fetchall()):
            c.execute(f"ALTER TABLE listings ADD COLUMN {col} {decl}")
    # auctions stored before ends_at existed (availability.py hides them once it passes)
    for r in c.execute("SELECT watch_id, id, auction FROM listings WHERE auction IS NOT NULL AND ends_at IS NULL").fetchall():
        ends = (json.loads(r["auction"] or "null") or {}).get("ends_at")
        if ends:
            c.execute("UPDATE listings SET ends_at=? WHERE watch_id=? AND id=?", (ends, r["watch_id"], r["id"]))
    # Shipping predictor (2026-12): import_ship used to default to a flat $35 for every watch; that default now
    # means "auto estimate" (NULL). Once only, so a value someone types in later is kept.
    if not c.execute("SELECT v FROM settings WHERE k='mig_import_ship_auto'").fetchone():
        c.execute("UPDATE watches SET import_ship=NULL WHERE import_ship=35")
        c.execute("INSERT INTO settings(k,v) VALUES('mig_import_ship_auto','1')")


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
          "max_price", "sizes", "retail", "ask_to_sale", "product_url", "import_ship", "import_duty",
          "interval_min", "enabled", "created_by"]


def save_watch(d, wid=None):
    vals = {k: d.get(k) for k in FIELDS if k in d}
    if isinstance(vals.get("sources"), (dict, list)):
        vals["sources"] = json.dumps(vals["sources"])
    with conn() as c:
        if wid:
            c.execute(f"UPDATE watches SET {', '.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), wid))
            return wid
        vals.setdefault("import_ship", None)   # auto shipping estimate (old databases still carry a column default of 35)
        sql = f"INSERT INTO watches ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})"
        if IS_PG:
            return c.execute(sql + " RETURNING id", tuple(vals.values())).fetchone()["id"]
        return c.execute(sql, tuple(vals.values())).lastrowid


def delete_watch(wid):
    with conn() as c:
        c.execute("DELETE FROM watches WHERE id=?", (wid,))
        c.execute("DELETE FROM listings WHERE watch_id=?", (wid,))
        c.execute("DELETE FROM refs WHERE watch_id=?", (wid,))


def get_setting(k, default=""):
    with conn() as c:
        r = c.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default


def set_setting(k, v):
    with conn() as c:
        c.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def comp_rows(c, wid, days=30):
    since = time.time() - days * 86400
    return c.execute("SELECT id, price, platform FROM listings WHERE watch_id=? AND ok=1 AND comp=1 AND last_seen>=?",
                     (wid, since)).fetchall()


def comp_prices(c, wid, days=30):
    return [r["price"] for r in comp_rows(c, wid, days)]


# ---------------------------------------------------------------- rate limits (IP hash)
def rate_ok(rkey, kind, limit, window_sec):
    now = time.time()
    with conn() as c:
        c.execute("DELETE FROM rate_events WHERE at < ?", (now - 2 * 86400,))
        n = c.execute("SELECT COUNT(*) AS n FROM rate_events WHERE rkey=? AND kind=? AND at>=?",
                      (rkey, kind, now - window_sec)).fetchone()["n"]
        if n >= limit:
            return False
        c.execute("INSERT INTO rate_events(rkey, kind, at) VALUES(?,?,?)", (rkey, kind, now))
    return True
