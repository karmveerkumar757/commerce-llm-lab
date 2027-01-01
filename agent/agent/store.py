import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
HOME = Path(os.getenv("COMMERCE_DATA", ROOT / "runtime")).resolve()
if os.getenv("LOCAL_DEMO") == "1":
    HOME = HOME / "local-demo"
HOME.mkdir(parents=True, exist_ok=True)


@contextmanager
def db():
    conn = sqlite3.connect(HOME / "commerce.sqlite", timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def setup():
    with db() as conn:
        conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, value TEXT, expires REAL);
        CREATE TABLE IF NOT EXISTS operations(key TEXT PRIMARY KEY, fingerprint TEXT, result TEXT);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, thread TEXT, at REAL, kind TEXT, details TEXT);
        CREATE TRIGGER IF NOT EXISTS no_edit BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'append only'); END;
        CREATE TRIGGER IF NOT EXISTS no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'append only'); END;
        CREATE TABLE IF NOT EXISTS attempts(thread TEXT PRIMARY KEY, buyer TEXT, at REAL);
        CREATE TABLE IF NOT EXISTS nonces(nonce TEXT PRIMARY KEY, at REAL);
        """)


def audit(thread, kind, details):
    with db() as conn:
        conn.execute(
            "INSERT INTO events(thread,at,kind,details) VALUES(?,?,?,?)",
            (thread, time.time(), kind, json.dumps(details)),
        )


def allowed(buyer, thread, reserve=False):
    with db() as conn:
        if reserve:
            conn.execute("BEGIN IMMEDIATE")
        used = conn.execute(
            "SELECT COUNT(*) FROM attempts WHERE buyer=? AND at>? AND thread<>?",
            (buyer, time.time() - 3600, thread),
        ).fetchone()[0]
        if used >= 3:
            return False
        if reserve:
            conn.execute("INSERT OR IGNORE INTO attempts VALUES(?,?,?)", (thread, buyer, time.time()))
        return True


def cached(key, seconds, fetch):
    with db() as conn:
        row = conn.execute(
            "SELECT value FROM cache WHERE key=? AND expires>?", (key, time.time())
        ).fetchone()
    if row:
        return json.loads(row[0])
    value = fetch()
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, json.dumps(value), time.time() + seconds)
        )
    return value


setup()
