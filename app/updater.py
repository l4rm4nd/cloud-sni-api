"""Incremental importer for https://github.com/trickest/cloud (ssl/*.csv).

Strategy:
  1. Keep a shallow, checkout-less git clone (objects only, ~250 MB): the first run clones,
     later runs `git fetch --depth 1` and so transfer only what changed, in one connection.
  2. `git ls-tree` lists every ssl/*.csv with its blob SHA; only files whose SHA differs
     from the stored one are parsed (read with `git cat-file`, no working tree needed).
  3. Each changed file is merged in a single transaction, so the API keeps serving the
     previous data until the swap commits (SQLite WAL).
  4. Files removed upstream are purged. A sanity guard refuses to purge when the
     listing looks broken (e.g. empty / drastically smaller than what we hold).
"""
import csv
import datetime as dt
import logging
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time

from . import db, kaeferjaeger

log = logging.getLogger("updater")

REPO_URL = os.getenv("TRICKEST_REPO_URL", "https://github.com/trickest/cloud.git")
BRANCH = os.getenv("TRICKEST_BRANCH", "main")
SUBDIR = os.getenv("TRICKEST_DIR", "ssl")
REPO_DIR = os.getenv("REPO_DIR", "/data/repo")
GIT_TIMEOUT = int(os.getenv("GIT_TIMEOUT", "1800"))
MAX_PURGE_RATIO = 0.5  # never delete more than half of the known files in one run

FILE_RE = re.compile(r"^ssl\d+\.csv$")
HOST_RE = re.compile(r"^(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z][a-z0-9-]{0,62}$")

csv.field_size_limit(1 << 24)
_run_lock = threading.Lock()
# Bump when the parsing rules change: all files are re-imported once (first_seen is preserved).
PARSER_VERSION = "3"
MAX_FAILED_RATIO = 0.01  # the dataset counts as ready if at most 1% of files failed
state = {"running": False, "last_run": None, "last_success": None, "last_error": None,
         "last_summary": None, "progress": None}


def _git(*args: str, cwd: str | None = REPO_DIR, timeout: int = GIT_TIMEOUT) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_GLOBAL": "/dev/null", "HOME": "/tmp"}
    r = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {r.stderr.strip()[:500]}")
    return r.stdout


def sync_repo() -> str:
    """Clone or update the shallow object-only mirror; returns the commit SHA."""
    if os.path.isdir(os.path.join(REPO_DIR, ".git")):
        try:
            _git("fetch", "--depth", "1", "--no-tags", "--prune", "origin", BRANCH)
            _git("update-ref", "refs/heads/mirror", "FETCH_HEAD")
            _git("reflog", "expire", "--expire=now", "--all")
            _git("gc", "--prune=now", "--quiet")
            return _git("rev-parse", "refs/heads/mirror").strip()
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            log.warning("fetch failed (%s), re-cloning", e)
    # Clone into a temp dir and swap, so a failed/partial clone never replaces a working mirror.
    tmp = REPO_DIR + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    _git("clone", "--depth", "1", "--single-branch", "--no-tags", "--no-checkout", "--branch", BRANCH,
         REPO_URL, tmp, cwd=None)
    _git("update-ref", "refs/heads/mirror", "HEAD", cwd=tmp)
    shutil.rmtree(REPO_DIR, ignore_errors=True)
    os.rename(tmp, REPO_DIR)
    return _git("rev-parse", "refs/heads/mirror").strip()


def list_remote(commit: str) -> dict[str, str]:
    """name -> blob SHA for every ssl/*.csv at the given commit."""
    out = _git("ls-tree", "-r", commit, f"{SUBDIR}/")
    files = {}
    for line in out.splitlines():
        meta, path = line.split("\t", 1)
        mode, kind, sha = meta.split()
        name = path.rsplit("/", 1)[-1]
        if kind == "blob" and FILE_RE.match(name):
            files[name] = sha
    return files


def parse_rows(lines):
    """Return ([(host, ip_int, wildcard)], {(org, ip_int, common_name)}) from the CSV lines of one file."""
    reader = csv.reader(lines)
    header = next(reader, None)
    if not header or header[0].strip().lower() != "ip address":
        raise ValueError(f"unexpected CSV header: {header}")
    # (host, ip) -> wildcard flag. A literal name wins over a wildcard for the same host/IP
    # (e.g. a cert for both "foo.example.com" and "*.foo.example.com"): the host definitely exists.
    found: dict[tuple[str, int], int] = {}
    orgs: set[tuple[str, int, str]] = set()
    for row in reader:
        if len(row) < 7:
            continue
        ip = db.ip_to_int(row[0].strip())
        if ip is None:
            continue
        org = " ".join(row[2].split())
        if org:
            orgs.add((org, ip, row[1].strip().lower()))
        for name in [row[1]] + row[6].split("|"):
            name = name.strip().lower().rstrip(".")
            wildcard = 0
            if name.startswith("*."):
                name, wildcard = name[2:], 1
            if not name or not HOST_RE.match(name):
                continue
            key = (name, ip)
            found[key] = wildcard if key not in found else min(found[key], wildcard)
    return [(name, ip, wildcard) for (name, ip), wildcard in found.items()], orgs


def read_file(blob_sha: str):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "HOME": "/tmp"}
    p = subprocess.Popen(["git", "cat-file", "blob", blob_sha], cwd=REPO_DIR, env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        rows = parse_rows(io.TextIOWrapper(p.stdout, encoding="utf-8", errors="replace", newline=""))
    finally:
        p.stdout.close()
        err = p.stderr.read().decode(errors="replace")
        if p.wait() != 0:
            raise RuntimeError(f"git cat-file {blob_sha}: {err.strip()[:200]}")
    return rows


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _purge_orphan_orgs(con) -> None:
    con.execute("DELETE FROM org_fts WHERE rowid IN (SELECT id FROM orgs WHERE NOT EXISTS "
                "(SELECT 1 FROM org_hosts WHERE org_id = orgs.id))")
    con.execute("DELETE FROM orgs WHERE NOT EXISTS (SELECT 1 FROM org_hosts WHERE org_id = orgs.id)")


def _replace_file(con, name: str, sha: str, parsed, bulk: bool = False) -> None:
    """Merge one file into the DB in a single transaction (readers see old or new, never a mix).

    Rows already known keep their first_seen and only get last_seen bumped; rows that
    are no longer in the file are removed. In `bulk` mode (first import, hosts started empty,
    no secondary indexes) there is nothing stale to remove and the row count is filled in later.
    Orphaned orgs are purged once per run by the caller.
    """
    rows, orgs = parsed
    ts = int(time.time())
    with con:
        row = con.execute("SELECT id FROM files WHERE name=?", (name,)).fetchone()
        if row:
            file_id = row[0]
        else:
            file_id = con.execute("INSERT INTO files(name, sha, imported_at) VALUES (?, '', ?)", (name, _now())).lastrowid
        # A host/ip pair that moved between files is taken over by the newest file.
        # Primary-key order keeps the B-tree writes local instead of random.
        con.executemany(
            "INSERT INTO hosts(rev_host, ip, wildcard, file_id, first_seen, last_seen) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(rev_host, ip) DO UPDATE SET wildcard=excluded.wildcard, "
            "file_id=excluded.file_id, last_seen=excluded.last_seen",
            ((rev, ip, w, file_id, ts, ts) for rev, ip, w in sorted((db.reverse_host(h), ip, w) for h, ip, w in rows)),
        )
        if not bulk:
            con.execute("DELETE FROM hosts WHERE file_id=? AND last_seen != ?", (file_id, ts))

        org_ids: dict[str, int] = {}
        for org in {o for o, _, _ in orgs}:
            r = con.execute("SELECT id FROM orgs WHERE name=?", (org,)).fetchone()
            if r is None:
                oid = con.execute("INSERT INTO orgs(name) VALUES (?)", (org,)).lastrowid
                con.execute("INSERT INTO org_fts(rowid, name) VALUES (?, ?)", (oid, org))
            else:
                oid = r[0]
            org_ids[org] = oid
        con.executemany(
            "INSERT INTO org_hosts(org_id, ip, cn, file_id, last_seen) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(org_id, ip, cn) DO UPDATE SET file_id=excluded.file_id, last_seen=excluded.last_seen",
            ((org_ids[o], ip, cn, file_id, ts) for o, ip, cn in orgs),
        )
        con.execute("DELETE FROM org_hosts WHERE file_id=? AND last_seen != ?", (file_id, ts))
        if bulk:
            con.execute("UPDATE files SET sha=?, imported_at=? WHERE id=?", (sha, _now(), file_id))
        else:
            con.execute(
                "UPDATE files SET sha=?, rows=(SELECT COUNT(*) FROM hosts WHERE file_id=?), imported_at=? WHERE id=?",
                (sha, file_id, _now(), file_id),
            )


def compute_stats(con) -> None:
    """Dataset totals for the dashboard (full scans, so only computed after an import, never per request)."""
    stats = {
        "files": con.execute("SELECT COUNT(*) FROM files").fetchone()[0],
        "entries": con.execute("SELECT COUNT(*) FROM hosts").fetchone()[0],
        "hostnames": con.execute("SELECT COUNT(DISTINCT rev_host) FROM hosts").fetchone()[0],
        "ips": con.execute("SELECT COUNT(DISTINCT ip) FROM hosts").fetchone()[0],
        "organizations": con.execute("SELECT COUNT(*) FROM orgs").fetchone()[0],
    }
    with con:
        db.set_meta(con, "stats", json.dumps(stats))


def run_update(db_path: str) -> dict:
    if not _run_lock.acquire(blocking=False):
        return {"skipped": "update already running"}
    state.update(running=True, last_run=time.time())
    try:
        commit = sync_repo()
        remote = list_remote(commit)
        if not remote:
            raise RuntimeError("remote listing is empty, refusing to update")
        con = db.connect(db_path)
        if db.get_meta(con, "parser_version") != PARSER_VERSION:
            with con:
                con.execute("UPDATE files SET sha=''")
                db.set_meta(con, "parser_version", PARSER_VERSION)
        known = {n: s for n, s in con.execute("SELECT name, sha FROM files") if not n.startswith(kaeferjaeger.NAME_PREFIX)}
        todo = [n for n, sha in remote.items() if known.get(n) != sha]
        kj_names = set(kaeferjaeger.source_names())
        gone = [n for n in known if n not in remote and n not in kj_names]
        if known and len(gone) > len(known) * MAX_PURGE_RATIO:
            raise RuntimeError(f"{len(gone)}/{len(known)} files vanished upstream, refusing to purge")

        failed: list[str] = []
        done = 0
        state["progress"] = {"done": 0, "total": len(todo)}

        def fetch(n):
            try:
                return n, download(n), None
            except Exception as e:  # noqa: BLE001
                return n, None, e

        # First import into an empty table: maintaining the secondary indexes row by row means
        # random I/O across GBs, so load without them and build each one with a single sort.
        # An interrupted bulk import (flag still set) simply continues in bulk mode.
        bulk = not db.has_hosts(con) or db.get_meta(con, "bulk_import") == "1"
        if bulk:
            log.info("first import: bulk mode, secondary indexes are built at the end")
            db.drop_host_indexes(con)
        kj_results = []
        for n in todo:
            try:
                rows = read_file(remote[n])
            except Exception as e:  # noqa: BLE001
                log.error("failed %s: %s", n, e)
                failed.append(n)
                continue
            _replace_file(con, n, remote[n], rows, bulk)
            done += 1
            state["progress"]["done"] = done
            if done % 200 == 0:
                log.info("imported %d/%d changed files", done, len(todo))

        for n in gone:
            with con:
                fid = con.execute("SELECT id FROM files WHERE name=?", (n,)).fetchone()[0]
                con.execute("DELETE FROM hosts WHERE file_id=?", (fid,))
                con.execute("DELETE FROM org_hosts WHERE file_id=?", (fid,))
                con.execute("DELETE FROM files WHERE id=?", (fid,))
        with con:
            _purge_orphan_orgs(con)

        kj = {p: {"status": "pending", "percent": 0} for p in kaeferjaeger.PROVIDERS}
        state["progress"] = {"kaeferjaeger": kj, "percent": 0}
        for provider in kaeferjaeger.PROVIDERS:
            try:
                kj_results.append(kaeferjaeger.import_provider(con, provider, HOST_RE, _now(), kj[provider], bulk))
                state["progress"]["percent"] = round(sum(v["percent"] for v in kj.values()) / len(kj), 1)
            except Exception as e:  # noqa: BLE001
                kj[provider]["status"] = "failed"
                log.error("failed kaeferjaeger/%s: %s", provider, e)
                failed.append(kaeferjaeger.NAME_PREFIX + provider)

        if bulk:
            state["progress"] = {"phase": "building indexes"}
            log.info("building indexes")
            db.create_host_indexes(con)
            counts = dict(con.execute("SELECT name, rows FROM files"))
            for r in kj_results:
                if not r.get("unchanged"):
                    r["rows"] = counts.get(kaeferjaeger.NAME_PREFIX + r["provider"])

        summary = {"commit": commit[:12], "remote_files": len(remote), "changed": len(todo), "imported": done,
                   "removed": len(gone), "failed": failed[:20], "failed_count": len(failed), "kaeferjaeger": kj_results}
        with con:
            db.set_meta(con, "last_update", _now())
            if not failed:
                db.set_meta(con, "last_complete_update", _now())
            # "ready" gates the lookup endpoints; set once and kept, later updates swap data in place
            if len(failed) <= len(remote) * MAX_FAILED_RATIO:
                db.set_meta(con, "ready", "1")
        if todo or gone or any(not r.get("unchanged") for r in kj_results) or not db.get_meta(con, "stats"):
            compute_stats(con)
        con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        con.close()
        state.update(last_summary=summary,
                     last_error=f"{len(failed)} files failed (retried next run)" if failed else None)
        if not failed:
            state["last_success"] = time.time()
        log.info("update finished: %s", summary)
        return summary
    except Exception as e:  # noqa: BLE001
        log.exception("update failed")
        state["last_error"] = str(e)
        return {"error": str(e)}
    finally:
        state["running"] = False
        state["progress"] = None
        _run_lock.release()


def scheduler(db_path: str, interval_hours: float) -> None:
    """Update at start-up, then every interval. Failures never kill the loop."""
    while True:
        run_update(db_path)
        time.sleep(max(interval_hours, 0.1) * 3600)
