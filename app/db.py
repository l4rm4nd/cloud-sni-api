"""SQLite storage for the cloud SNI dataset.

Layout (optimised for "give me everything under example.com"):
  hosts(rev_host, ip, wildcard, file_id) WITHOUT ROWID, PRIMARY KEY (rev_host, ip)
  rev_host is the hostname with its labels reversed ("com.example.www"), so a
  domain and all of its subdomains form one contiguous key range that the
  primary key answers with a pure B-tree range scan.
"""
import ipaddress
from datetime import datetime, timezone
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    sha TEXT NOT NULL,
    rows INTEGER NOT NULL DEFAULT 0,
    imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hosts (
    rev_host TEXT NOT NULL,
    ip INTEGER NOT NULL,
    wildcard INTEGER NOT NULL DEFAULT 0,
    file_id INTEGER NOT NULL,
    first_seen INTEGER NOT NULL DEFAULT 0,
    last_seen INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (rev_host, ip)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS hosts_ip ON hosts (ip);
CREATE INDEX IF NOT EXISTS hosts_file ON hosts (file_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS orgs (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS org_hosts (
    org_id INTEGER NOT NULL,
    ip INTEGER NOT NULL,
    cn TEXT NOT NULL,
    file_id INTEGER NOT NULL,
    last_seen INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (org_id, ip, cn)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS org_hosts_file ON org_hosts (file_id);
-- rowid = orgs.id; the trigram tokenizer gives case-insensitive substring matching
CREATE VIRTUAL TABLE IF NOT EXISTS org_fts USING fts5(name, tokenize='trigram');
"""


def reverse_host(host: str) -> str:
    return ".".join(reversed(host.split(".")))


def unreverse_host(rev: str) -> str:
    return ".".join(reversed(rev.split(".")))


def connect(path: str, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        con = sqlite3.connect(path, timeout=60, check_same_thread=False)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.executescript(SCHEMA)
        _migrate(con)
    con.execute("PRAGMA cache_size=-65536")
    con.execute("PRAGMA mmap_size=1073741824")
    return con


def _migrate(con: sqlite3.Connection) -> None:
    """Databases created before first_seen/last_seen existed: backfill from the file import time."""
    cols = {r[1] for r in con.execute("PRAGMA table_info(hosts)")}
    if "first_seen" in cols:
        return
    with con:
        con.execute("ALTER TABLE hosts ADD COLUMN first_seen INTEGER NOT NULL DEFAULT 0")
        con.execute("ALTER TABLE hosts ADD COLUMN last_seen INTEGER NOT NULL DEFAULT 0")
        con.execute(
            "UPDATE hosts SET first_seen = (SELECT CAST(strftime('%s', imported_at) AS INTEGER) FROM files WHERE id = hosts.file_id), "
            "last_seen = (SELECT CAST(strftime('%s', imported_at) AS INTEGER) FROM files WHERE id = hosts.file_id)")


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


_local = threading.local()


def reader(path: str) -> sqlite3.Connection:
    """One read-only connection per thread (the schema is created at start-up)."""
    con = getattr(_local, "con", None)
    if con is None:
        con = _local.con = connect(path, readonly=True)
    return con


def get_meta(con: sqlite3.Connection, key: str) -> str | None:
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))


def ip_to_int(ip: str) -> int | None:
    try:
        return int(ipaddress.IPv4Address(ip))
    except ValueError:
        return None
