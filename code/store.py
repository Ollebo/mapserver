"""The mapserver's own state: files, map metadata, the sync queue and settings.

It is separate from terracotta's tile store. The web process and the worker
process both use it, so every call opens its own connection.
"""
import json
import os
import sqlite3
import time
from contextlib import contextmanager


SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,          -- relative to the maps folder
    map_id TEXT UNIQUE NOT NULL,
    fingerprint TEXT NOT NULL,      -- as last seen by the scanner
    seen_at REAL NOT NULL,          -- when that fingerprint first appeared
    stable INTEGER NOT NULL DEFAULT 0,
    missing INTEGER NOT NULL DEFAULT 0,
    processed TEXT,                 -- fingerprint of the last finished build
    status TEXT NOT NULL,           -- pending | processing | ready | failed
    error TEXT,
    space_id TEXT,
    cog_dir TEXT,
    outputs TEXT,                   -- {terracotta variant key: COG path}
    variants TEXT,                  -- [{variant, colormap, singleband}]
    map_data TEXT
);
CREATE TABLE IF NOT EXISTS map_meta (
    map_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    access TEXT NOT NULL DEFAULT 'private'
);
CREATE TABLE IF NOT EXISTS sync_queue (
    map_id TEXT PRIMARY KEY,
    op TEXT NOT NULL,               -- put | delete
    seq INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt REAL NOT NULL DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

JSON_COLUMNS = ("outputs", "variants", "map_data")


def db_path():
    return os.environ.get("MAPSERVER_DB", "/data/db/mapserver.sqlite")


@contextmanager
def connect():
    conn = sqlite3.connect(db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    os.makedirs(os.path.dirname(db_path()) or ".", exist_ok=True)
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
    _import_old_settings()


def _import_old_settings():
    """Earlier releases kept the Settings page values inside terracotta's database."""
    old = os.environ.get("TERRACOTTA_DB_PATH", "/data/db/terracotta.sqlite")
    if get("migrated:settings") or not os.path.isfile(old):
        return
    try:
        conn = sqlite3.connect(old, timeout=5)
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        conn.close()
    except sqlite3.Error:
        rows = []
    for name, value in rows:
        if name in ("ollebo_key", "terracotta_public_url") and value:
            put("setting:" + name, value)
    put("migrated:settings", "1")


# --- key/value -------------------------------------------------------------

def get(key, default=None):
    with connect() as conn:
        row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def put(key, value):
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", (key, value))


def pop(key):
    """Read and remove a one-off request flag."""
    with connect() as conn:
        return conn.execute("DELETE FROM kv WHERE key = ?", (key,)).rowcount > 0


# --- files -----------------------------------------------------------------

def _file(row):
    if row is None:
        return None
    item = dict(row)
    for column in JSON_COLUMNS:
        item[column] = json.loads(item[column]) if item[column] else None
    return item


def files():
    with connect() as conn:
        rows = conn.execute("SELECT * FROM files ORDER BY path").fetchall()
    return [_file(r) for r in rows]


def file_by(column, value):
    assert column in ("path", "map_id")
    with connect() as conn:
        row = conn.execute("SELECT * FROM files WHERE {0} = ?".format(column), (value,)).fetchone()
    return _file(row)


def add_file(path, map_id, fingerprint, name):
    with connect() as conn:
        conn.execute(
            "INSERT INTO files (path, map_id, fingerprint, seen_at, status) "
            "VALUES (?, ?, ?, ?, 'pending')",
            (path, map_id, fingerprint, time.time()),
        )
        # Kept when a file is removed, so a file that comes back keeps its settings.
        conn.execute("INSERT OR IGNORE INTO map_meta (map_id, name) VALUES (?, ?)", (map_id, name))


def update_file(path, **values):
    for column in JSON_COLUMNS:
        if values.get(column) is not None:
            values[column] = json.dumps(values[column])
    columns = ", ".join("{0} = ?".format(c) for c in values)
    with connect() as conn:
        conn.execute(
            "UPDATE files SET {0} WHERE path = ?".format(columns), list(values.values()) + [path]
        )


def delete_file(path):
    with connect() as conn:
        conn.execute("DELETE FROM files WHERE path = ?", (path,))


def claim_job():
    """Take one stable pending file, or None."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM files WHERE status = 'pending' AND stable = 1 ORDER BY path LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        conn.execute("UPDATE files SET status = 'processing' WHERE path = ?", (row["path"],))
    return _file(row)


def reset_interrupted():
    with connect() as conn:
        conn.execute("UPDATE files SET status = 'pending' WHERE status = 'processing'")


# --- map metadata ------------------------------------------------------------

def meta(map_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM map_meta WHERE map_id = ?", (map_id,)).fetchone()
    return dict(row) if row else {"map_id": map_id, "name": map_id, "tags": "", "access": "private"}


def save_meta(map_id, name, tags, access):
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO map_meta (map_id, name, tags, access) VALUES (?, ?, ?, ?)",
            (map_id, name, tags, access),
        )


# --- sync queue --------------------------------------------------------------

def enqueue(map_id, op):
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO sync_queue (map_id, op, seq) VALUES "
            "(?, ?, (SELECT COALESCE(MAX(seq), 0) + 1 FROM sync_queue))",
            (map_id, op),
        )


def queue(due_before=None):
    sql, args = "SELECT * FROM sync_queue", ()
    if due_before is not None:
        sql, args = sql + " WHERE next_attempt <= ?", (due_before,)
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql + " ORDER BY seq", args).fetchall()]


def done(item):
    # seq guards against dropping a newer change made while this one was sent.
    with connect() as conn:
        conn.execute(
            "DELETE FROM sync_queue WHERE map_id = ? AND seq = ?", (item["map_id"], item["seq"])
        )


def retry_later(item, error, delay):
    with connect() as conn:
        conn.execute(
            "UPDATE sync_queue SET attempts = attempts + 1, next_attempt = ?, error = ? "
            "WHERE map_id = ? AND seq = ?",
            (time.time() + delay, error, item["map_id"], item["seq"]),
        )


def retry_now():
    """After reconnecting, don't sit out the delays from the outage."""
    with connect() as conn:
        conn.execute("UPDATE sync_queue SET next_attempt = 0")
