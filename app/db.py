"""Tiny SQLite store: settings, collections and run history."""
import json
import sqlite3
import threading
import time
from typing import Any, Optional

from . import config

_lock = threading.RLock()
_conn: Optional[sqlite3.Connection] = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule TEXT NOT NULL,
    created REAL,
    updated REAL,
    last_run REAL,
    last_status TEXT,
    last_message TEXT,
    fails INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collection_id INTEGER,
    started REAL,
    status TEXT,
    message TEXT
);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collection_id INTEGER,
    at REAL,
    round REAL,
    total INTEGER,
    new INTEGER,
    n_added INTEGER,
    n_removed INTEGER,
    added TEXT,
    removed TEXT
);
CREATE INDEX IF NOT EXISTS changes_by_collection ON changes(collection_id);
CREATE TABLE IF NOT EXISTS rounds (at REAL PRIMARY KEY, built INTEGER, changed INTEGER);
"""


def connect(path=None) -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            config.ensure_dirs()
            _conn = sqlite3.connect(str(path or config.DB_PATH), check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.executescript(SCHEMA)
            if "fails" not in [r["name"] for r in _conn.execute("PRAGMA table_info(collections)")]:
                _conn.execute("ALTER TABLE collections ADD COLUMN fails INTEGER DEFAULT 0")  # made before 0.3.1
            _conn.commit()
        return _conn


def reset_for_tests(path) -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn = None
        connect(path)


# ---- settings -------------------------------------------------------------

def get_setting(key: str, default: Any = None) -> Any:
    with _lock:
        row = connect().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    return json.loads(row["value"])


def set_setting(key: str, value: Any) -> None:
    with _lock:
        c = connect()
        if value is None:
            c.execute("DELETE FROM settings WHERE key=?", (key,))
        else:
            c.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )
        c.commit()


# ---- collections ----------------------------------------------------------

def _row_to_dict(row) -> dict:
    return {
        "id": row["id"],
        "rule": json.loads(row["rule"]),
        "created": row["created"],
        "updated": row["updated"],
        "last_run": row["last_run"],
        "last_status": row["last_status"],
        "last_message": row["last_message"],
        "fails": row["fails"] or 0,
    }


def list_collections() -> list:
    with _lock:
        rows = connect().execute("SELECT * FROM collections ORDER BY id").fetchall()
    return [_row_to_dict(r) for r in rows]


def get_collection(cid: int) -> Optional[dict]:
    with _lock:
        row = connect().execute("SELECT * FROM collections WHERE id=?", (cid,)).fetchone()
    return _row_to_dict(row) if row else None


def add_collection(rule: dict) -> dict:
    now = time.time()
    with _lock:
        c = connect()
        cur = c.execute(
            "INSERT INTO collections(rule,created,updated) VALUES(?,?,?)",
            (json.dumps(rule), now, now),
        )
        c.commit()
        return get_collection(cur.lastrowid)


def update_collection(cid: int, rule: dict) -> Optional[dict]:
    with _lock:
        c = connect()
        c.execute(
            "UPDATE collections SET rule=?, updated=? WHERE id=?",
            (json.dumps(rule), time.time(), cid),
        )
        c.commit()
    return get_collection(cid)


def delete_collection(cid: int) -> None:
    with _lock:
        c = connect()
        c.execute("DELETE FROM collections WHERE id=?", (cid,))
        c.execute("DELETE FROM runs WHERE collection_id=?", (cid,))
        c.execute("DELETE FROM changes WHERE collection_id=?", (cid,))
        c.commit()


def record_run(cid: int, status: str, message: str, failed: Optional[bool] = None) -> float:
    """`failed` (default: status is "error") counts failures in a row, for retries. Returns the time saved."""
    failed = status == "error" if failed is None else failed
    now = time.time()
    with _lock:
        c = connect()
        c.execute(
            "UPDATE collections SET last_run=?, last_status=?, last_message=?, "
            "fails=CASE WHEN ? THEN COALESCE(fails, 0) + 1 ELSE 0 END WHERE id=?",
            (now, status, message, 1 if failed else 0, cid),
        )
        c.execute(
            "INSERT INTO runs(collection_id,started,status,message) VALUES(?,?,?,?)",
            (cid, now, status, message),
        )
        # keep history short
        c.execute(
            "DELETE FROM runs WHERE id NOT IN (SELECT id FROM runs ORDER BY id DESC LIMIT 500)"
        )
        c.commit()
    return now


# ---- what builds changed (see changes.py) ---------------------------------

def add_change(cid, at, round_, total, new, n_added, n_removed, added, removed, keep) -> None:
    with _lock:
        c = connect()
        if not c.execute("SELECT 1 FROM collections WHERE id=?", (cid,)).fetchone():
            return  # deleted while it was building
        c.execute("INSERT INTO changes(collection_id,at,round,total,new,n_added,n_removed,added,removed) "
                  "VALUES(?,?,?,?,?,?,?,?,?)", (cid, at, round_, total, int(new), n_added, n_removed, added, removed))
        c.execute("DELETE FROM changes WHERE collection_id=? AND id NOT IN "
                  "(SELECT id FROM changes WHERE collection_id=? ORDER BY id DESC LIMIT ?)", (cid, cid, keep))
        c.commit()


def count_build(round_: float, changed: bool, keep: int) -> None:
    with _lock:
        c = connect()
        c.execute("INSERT INTO rounds(at,built,changed) VALUES(?,1,?) ON CONFLICT(at) DO UPDATE SET "
                  "built=built+1, changed=changed+excluded.changed", (round_, int(changed)))
        c.execute("DELETE FROM rounds WHERE at NOT IN (SELECT at FROM rounds ORDER BY at DESC LIMIT ?)", (keep,))
        c.commit()


def changes(cid: Optional[int] = None) -> list:
    """Kept changes, newest first: of one collection, or of all with their rule."""
    with _lock:
        return connect().execute(
            "SELECT h.*, c.rule FROM changes h JOIN collections c ON c.id=h.collection_id "
            "WHERE ? IS NULL OR h.collection_id=? ORDER BY h.id DESC", (cid, cid)).fetchall()


def rounds() -> list:
    with _lock:
        return connect().execute("SELECT * FROM rounds ORDER BY at DESC").fetchall()


def last_changes() -> dict:
    """{collection id: {new, added, removed}} for collections whose last build changed them."""
    with _lock:
        rows = connect().execute("SELECT h.collection_id, h.new, h.n_added, h.n_removed FROM changes h "
                                 "JOIN collections c ON c.id=h.collection_id AND c.last_run=h.at").fetchall()
    return {r["collection_id"]: {"new": bool(r["new"]), "added": r["n_added"], "removed": r["n_removed"]} for r in rows}


def clean_messages(clean) -> int:
    """Run `clean` over saved build results that look like they hold a key. Returns how many changed."""
    n = 0
    with _lock:
        c = connect()
        for table, col in (("runs", "message"), ("collections", "last_message")):
            rows = c.execute(f"SELECT id, {col} AS m FROM {table} WHERE {col} LIKE '%key=%' OR {col} LIKE '%oken=%'").fetchall()
            for r in rows:
                new = clean(r["m"])
                if new != r["m"]:
                    c.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (new, r["id"]))
                    n += 1
        c.commit()
    return n


def recent_runs(limit: int = 50) -> list:
    with _lock:
        rows = connect().execute(
            "SELECT r.*, c.rule FROM runs r LEFT JOIN collections c ON c.id=r.collection_id "
            "ORDER BY r.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    out = []
    for r in rows:
        name = json.loads(r["rule"]).get("name") if r["rule"] else "(deleted)"
        out.append({"collection_id": r["collection_id"], "name": name, "started": r["started"],
                    "status": r["status"], "message": r["message"]})
    return out
