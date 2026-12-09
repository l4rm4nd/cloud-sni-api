"""Streaming importer for the kaeferjaeger.gay SNI scans (one large text file per cloud provider).

Line format: `1.2.3.4:443 -- [name1 name2 *.wild.example.com]`

The files are hundreds of MB (Amazon ~1 GB) and refreshed daily, so:
  * a conditional GET (If-None-Match / If-Modified-Since) skips unchanged files for free;
  * the body is streamed and merged in batches, so memory stays bounded;
  * rows seen in the run get a fresh last_seen, afterwards rows of that source that were not
    seen are deleted (first_seen is preserved for rows that persist);
  * the stale-row purge is skipped if the download was truncated or the file shrank drastically.
"""
import logging
import os
import re
import time
import urllib.error
import urllib.request

from . import db

log = logging.getLogger("kaeferjaeger")

BASE_URL = os.getenv("KJ_BASE_URL", "https://kaeferjaeger.gay/sni-ip-ranges")
# Comma separated provider directories; set empty to disable this source.
PROVIDERS = [p.strip() for p in os.getenv("KJ_PROVIDERS", "amazon,digitalocean,google,microsoft,oracle").split(",") if p.strip()]
BATCH_LINES = int(os.getenv("KJ_BATCH_LINES", "200000"))
HTTP_TIMEOUT = int(os.getenv("KJ_HTTP_TIMEOUT", "120"))
MIN_KEEP_RATIO = 0.5  # refuse to purge if the new file has fewer than half the rows we held
NAME_PREFIX = "kaeferjaeger-"

LINE_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}):\d+ -- \[(.*)\]\s*$")


def source_names() -> list[str]:
    return [NAME_PREFIX + p for p in PROVIDERS]


def parse_line(line: str, host_re):
    """Yield (host, ip_int, wildcard) for one line (a literal name wins over a wildcard)."""
    m = LINE_RE.match(line)
    if not m:
        return []
    ip = db.ip_to_int(m.group(1))
    if ip is None:
        return []
    found: dict[str, int] = {}
    for name in m.group(2).split():
        name = name.lower().rstrip(".")
        wildcard = 0
        if name.startswith("*."):
            name, wildcard = name[2:], 1
        if not name or not host_re.match(name):
            continue
        found[name] = min(found.get(name, 1), wildcard)
    return [(h, ip, w) for h, w in found.items()]


def _flush(con, file_id: int, ts: int, batch: dict) -> None:
    # Within one run a literal name beats a wildcard; rows from older runs are simply overwritten.
    # Keys are (rev_host, ip): inserting in primary-key order keeps B-tree writes local.
    with con:
        con.executemany(
            "INSERT INTO hosts(rev_host, ip, wildcard, file_id, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(rev_host, ip) DO UPDATE SET "
            "wildcard=CASE WHEN hosts.last_seen = excluded.last_seen AND hosts.file_id = excluded.file_id "
            "THEN MIN(hosts.wildcard, excluded.wildcard) ELSE excluded.wildcard END, "
            "file_id=excluded.file_id, last_seen=excluded.last_seen",
            ((rev, ip, w, file_id, ts, ts) for (rev, ip), w in sorted(batch.items())),
        )


def import_provider(con, provider: str, host_re, now_iso: str, progress: dict | None = None,
                    bulk: bool = False) -> dict:
    """Download and merge one provider file; returns a small summary dict.

    `progress` is a dict updated in place with "status" and "percent" for status reporting.
    `bulk` means the hosts table started empty and has no secondary indexes: there are no stale
    rows to purge, and the row count is left to the caller (it needs the file_id index).
    """
    progress = progress if progress is not None else {}
    name = NAME_PREFIX + provider
    url = f"{BASE_URL}/{provider}/ipv4_merged_sni.txt"
    row = con.execute("SELECT id, sha, rows FROM files WHERE name=?", (name,)).fetchone()
    old_validator = row[1] if row else ""
    headers = {"User-Agent": "cloud-sni-api"}
    if old_validator:
        # validator is "etag|last-modified"
        etag, _, lastmod = old_validator.partition("|")
        if etag:
            headers["If-None-Match"] = etag
        if lastmod:
            headers["If-Modified-Since"] = lastmod
    try:
        resp = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=HTTP_TIMEOUT)
    except urllib.error.HTTPError as e:
        if e.code == 304:
            progress.update(status="unchanged", percent=100)
            return {"provider": provider, "unchanged": True}
        raise

    with resp:
        validator = f"{resp.headers.get('ETag', '')}|{resp.headers.get('Last-Modified', '')}"
        expected = int(resp.headers.get("Content-Length") or 0)
        progress.update(status="importing", percent=0)
        if row:
            file_id = row[0]
        else:
            file_id = con.execute("INSERT INTO files(name, sha, imported_at) VALUES (?, '', ?)", (name, now_iso)).lastrowid
            con.commit()
        ts = int(time.time())
        received = lines = 0
        batch: dict[tuple[str, int], int] = {}
        for raw in resp:
            received += len(raw)
            lines += 1
            for h, ip, w in parse_line(raw.decode("utf-8", errors="replace"), host_re):
                key = (db.reverse_host(h), ip)
                batch[key] = min(batch.get(key, 1), w)
            if lines % BATCH_LINES == 0:
                _flush(con, file_id, ts, batch)
                batch.clear()
                if expected:
                    progress["percent"] = min(99.0, round(received * 100 / expected, 1))
        _flush(con, file_id, ts, batch)

    if expected and received != expected:
        raise RuntimeError(f"{name}: truncated download ({received}/{expected} bytes)")

    if bulk:
        with con:
            con.execute("UPDATE files SET sha=?, imported_at=? WHERE id=?", (validator, now_iso, file_id))
        progress.update(status="done", percent=100)
        return {"provider": provider, "lines": lines, "rows": None}

    with con:
        new_rows = con.execute("SELECT COUNT(*) FROM hosts WHERE file_id=? AND last_seen=?", (file_id, ts)).fetchone()[0]
        old_rows = row[2] if row else 0
        if old_rows and new_rows < old_rows * MIN_KEEP_RATIO:
            raise RuntimeError(f"{name}: only {new_rows} rows vs {old_rows} before, refusing to purge")
        con.execute("DELETE FROM hosts WHERE file_id=? AND last_seen != ?", (file_id, ts))
        con.execute("UPDATE files SET sha=?, rows=?, imported_at=? WHERE id=?", (validator, new_rows, now_iso, file_id))
    progress.update(status="done", percent=100)
    return {"provider": provider, "lines": lines, "rows": new_rows}
