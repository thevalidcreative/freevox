"""SQLite storage. One short-lived connection per operation keeps this safe across threads."""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL, created_at REAL NOT NULL, verified INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS email_tokens(
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, key_hash TEXT UNIQUE NOT NULL, hint TEXT NOT NULL, created_at REAL NOT NULL, last_used REAL);
CREATE TABLE IF NOT EXISTS voices(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, kind TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', data TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS generations(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, title TEXT NOT NULL, status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, step TEXT NOT NULL DEFAULT '',
  error TEXT, file TEXT, source TEXT, duration REAL, params TEXT NOT NULL DEFAULT '{}', result TEXT, created_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS gen_user ON generations(user_id, created_at DESC);
CREATE TABLE IF NOT EXISTS projects(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  title TEXT NOT NULL, data TEXT NOT NULL, updated_at REAL NOT NULL);
"""
_JSON = {"params", "result", "data"}


def new_id() -> str:
    return uuid.uuid4().hex[:20]


@contextmanager
def connect():
    con = sqlite3.connect(config.DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def init_schema() -> None:
    with connect() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        if "verified" not in {r["name"] for r in c.execute("PRAGMA table_info(users)")}:
            # Accounts made before verification existed keep working.
            c.execute("ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 1")


def init() -> None:
    init_schema()
    with connect() as c:
        # Work that was running when the server stopped cannot be resumed.
        c.execute("UPDATE generations SET status='error', error='The server restarted while this was running. Please try again.' "
                  "WHERE status IN ('queued','running')")
        for t in ("sessions", "email_tokens"):
            c.execute(f"DELETE FROM {t} WHERE expires_at < ?", (time.time(),))


def _out(row):
    if row is None:
        return None
    d = dict(row)
    for k in _JSON & d.keys():
        d[k] = json.loads(d[k]) if d[k] else None
    return d


def one(sql: str, *args):
    with connect() as c:
        rows = c.execute(sql, args).fetchall()
        return _out(rows[0]) if rows else None


def all(sql: str, *args) -> list[dict]:
    with connect() as c:
        return [_out(r) for r in c.execute(sql, args).fetchall()]


def run(sql: str, *args) -> int:
    with connect() as c:
        return c.execute(sql, args).rowcount


def insert(table: str, **v) -> None:
    v = {k: json.dumps(x) if k in _JSON and x is not None else x for k, x in v.items()}
    run(f"INSERT INTO {table}({','.join(v)}) VALUES({','.join('?' * len(v))})", *v.values())


def update(table: str, id: str, **v) -> None:
    v = {k: json.dumps(x) if k in _JSON and x is not None else x for k, x in v.items()}
    run(f"UPDATE {table} SET {','.join(k + '=?' for k in v)} WHERE id=?", *v.values(), id)
