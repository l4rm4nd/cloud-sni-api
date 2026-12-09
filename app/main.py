import hmac
import json
import ipaddress
import logging
import os
import re
import threading
import time
from datetime import datetime
from difflib import SequenceMatcher
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from . import db, updater, web
from .shared_suffixes import shared_info

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DB_PATH = os.getenv("DB_PATH", "/data/cloud-sni.db")
API_KEY = os.getenv("API_KEY", "")
INTERVAL_HOURS = float(os.getenv("UPDATE_INTERVAL_HOURS", "12"))
MAX_LIMIT = int(os.getenv("MAX_RESULTS", "5000"))
DOMAIN_RE = re.compile(r"^(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\.)+[a-z][a-z0-9-]{0,62}$")


@asynccontextmanager
async def lifespan(_: FastAPI):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db.connect(DB_PATH).close()  # make sure the schema exists before readers open
    if os.getenv("DISABLE_UPDATER") != "1":
        threading.Thread(target=updater.scheduler, args=(DB_PATH, INTERVAL_HOURS), daemon=True).start()
    web.start(API_KEY)
    yield


app = FastAPI(title="OSINTIA cloud SNI lookup", lifespan=lifespan)

# Comma-separated allowed browser origins (e.g. the bundled frontend); disabled when empty
CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
if CORS_ORIGINS:
    app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["GET"],
                       allow_headers=["Authorization", "X-API-Key"])


def auth(authorization: str | None = Header(default=None), x_api_key: str | None = Header(default=None)):
    if not API_KEY:
        return
    supplied = x_api_key or (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied.encode(), API_KEY.encode()):
        raise HTTPException(401, "invalid api key")


def require_ready():
    """Don't serve partial data while the very first import is still running."""
    if db.get_meta(db.reader(DB_PATH), "ready") != "1":
        raise HTTPException(503, detail={"error": "initial import in progress", "progress": updater.state["progress"],
                                         "last_error": updater.state["last_error"]},
                            headers={"Retry-After": "60"})


def _reference_time(con) -> int:
    """Epoch of the last completed sync (falls back to now): the anchor for max_age_days."""
    last = db.get_meta(con, "last_complete_update")
    if last:
        try:
            return int(datetime.fromisoformat(last).timestamp())
        except ValueError:
            pass
    return int(time.time())


def _ip(n: int) -> str:
    return str(ipaddress.IPv4Address(n))


def _cidr24(n: int) -> str:
    return f"{_ip(n & 0xFFFFFF00)}/24"


@app.get("/health")
def health():
    n = db.reader(DB_PATH).execute("SELECT COUNT(*) FROM files").fetchone()[0]
    return {"status": "ok" if db.get_meta(db.reader(DB_PATH), "ready") == "1" else "importing", "files": n}


@app.get("/status", dependencies=[Depends(auth)])
def status():
    con = db.reader(DB_PATH)
    files, rows = con.execute("SELECT COUNT(*), COALESCE(SUM(rows),0) FROM files").fetchone()
    return {"files": files, "rows": rows, "last_update": db.get_meta(con, "last_update"),
            "last_complete_update": db.get_meta(con, "last_complete_update"),
            "ready": db.get_meta(con, "ready") == "1", "updater": updater.state}


@app.get("/stats", dependencies=[Depends(auth)])
def stats():
    """Dataset totals, refreshed after every import."""
    con = db.reader(DB_PATH)
    raw = db.get_meta(con, "stats")
    return {**(json.loads(raw) if raw else {}), "last_update": db.get_meta(con, "last_complete_update")}


@app.post("/refresh", dependencies=[Depends(auth)], status_code=202)
def refresh():
    if updater.state["running"]:
        return {"status": "already running"}
    threading.Thread(target=updater.run_update, args=(DB_PATH,), daemon=True).start()
    return {"status": "started"}


@app.get("/search", dependencies=[Depends(auth), Depends(require_ready)])
def search(domain: str = Query(..., min_length=3, max_length=253),
           subdomains: bool = True,
           limit: int = Query(1000, ge=1),
           cursor: str | None = Query(None, max_length=300),
           max_age_days: int | None = Query(None, ge=1)):
    """Hostnames seen in cloud certificates for `domain` (and its subdomains) with their IPs.

    Paginated by hostname: when `truncated` is true, pass `next_cursor` as `cursor` for the next page.
    `max_age_days` drops entries not confirmed by an import within that many days (measured from the
    last completed sync), which filters out stale data from retired ranges.
    """
    d = domain.strip().lower().rstrip(".").removeprefix("*.")
    if not DOMAIN_RE.match(d):
        raise HTTPException(400, "invalid domain")
    limit = min(limit, MAX_LIMIT)
    rev = db.reverse_host(d)
    con = db.reader(DB_PATH)
    # PK range scans: the exact name, plus every key in ["<rev>.", "<rev>/") = all subdomains
    # ('/' is the character right after '.').
    where = "(rev_host = :rev OR (rev_host >= :lo AND rev_host < :hi))" if subdomains else "rev_host = :rev"
    params: dict = {"rev": rev, "lo": rev + ".", "hi": rev + "/", "limit": limit + 1}
    if not subdomains:
        params.pop("lo"), params.pop("hi")
    if cursor:
        where += " AND rev_host > :cursor"
        params["cursor"] = cursor
    if max_age_days:
        where += " AND last_seen >= :cutoff"
        params["cutoff"] = _reference_time(con) - max_age_days * 86400
    rows = con.execute(
        f"SELECT rev_host, ip, wildcard, first_seen, last_seen FROM hosts WHERE {where} "
        "ORDER BY rev_host, ip LIMIT :limit", params).fetchall()

    truncated = len(rows) > limit
    next_cursor = None
    if truncated:
        overflow_host = rows[limit][0]
        rows = rows[:limit]
        # Keep pages on whole-host boundaries: drop the trailing, possibly incomplete host.
        complete = [r for r in rows if r[0] != overflow_host]
        if complete:
            rows = complete
        next_cursor = rows[-1][0]

    hosts: dict[str, dict] = {}
    ranges: dict[str, set] = {}
    for rev_host, ip, wildcard, first, last in rows:
        name = db.unreverse_host(rev_host)
        h = hosts.setdefault(name, {"hostname": name, "wildcard": True, "first_seen": first, "last_seen": last, "ips": []})
        h["ips"].append({"ip": _ip(ip), "first_seen": db.iso(first), "last_seen": db.iso(last)})
        # wildcard=true means the name was ONLY ever seen as "*.<name>" - not a confirmed host.
        h["wildcard"] = h["wildcard"] and bool(wildcard)
        h["first_seen"] = min(h["first_seen"], first)
        h["last_seen"] = max(h["last_seen"], last)
        ranges.setdefault(_cidr24(ip), set()).add(name)
    for h in hosts.values():
        h["first_seen"], h["last_seen"] = db.iso(h["first_seen"]), db.iso(h["last_seen"])
    is_shared, parent = shared_info(d)
    return {
        "domain": d,
        # True: `domain` is itself a multi-tenant cloud suffix, hits belong to unrelated customers.
        "shared_suffix": is_shared,
        # Set when `domain` is a tenant name below such a suffix (ownership must be confirmed separately).
        "under_shared_suffix": parent,
        "truncated": truncated,
        "next_cursor": next_cursor,
        "hostnames": sorted(hosts.values(), key=lambda x: x["hostname"]),
        "ranges": [{"cidr": c, "hostnames": sorted(v)} for c, v in sorted(ranges.items())],
    }


@app.get("/orgs", dependencies=[Depends(auth), Depends(require_ready)])
def search_orgs(q: str = Query(..., min_length=3, max_length=100), limit: int = Query(25, ge=1, le=200)):
    """Fuzzy (case-insensitive substring, trigram) search over certificate organization names.

    Every whitespace-separated word of `q` (at least 3 characters) must occur in the name.
    """
    words = [w for w in q.lower().split() if len(w) >= 3]
    if not words:
        raise HTTPException(400, "q needs at least one word of 3+ characters")
    match = " AND ".join('"' + w.replace('"', '""') + '"' for w in words)
    con = db.reader(DB_PATH)
    rows = con.execute(
        "SELECT o.id, o.name, (SELECT COUNT(*) FROM org_hosts h WHERE h.org_id = o.id) "
        "FROM org_fts f JOIN orgs o ON o.id = f.rowid WHERE org_fts MATCH ? LIMIT 2000", (match,)).fetchall()
    needle = " ".join(words)
    # Best first: closest in length / similarity to the query, then the most certificates.
    rows.sort(key=lambda r: (-SequenceMatcher(None, needle, r[1].lower()).ratio(), -r[2]))
    return {"query": q, "results": [{"id": i, "name": n, "entries": c} for i, n, c in rows[:limit]]}


@app.get("/org/{org_id}", dependencies=[Depends(auth), Depends(require_ready)])
def org_detail(org_id: int):
    con = db.reader(DB_PATH)
    org = con.execute("SELECT name FROM orgs WHERE id=?", (org_id,)).fetchone()
    if org is None:
        raise HTTPException(404, "unknown organization")
    rows = con.execute("SELECT ip, cn FROM org_hosts WHERE org_id=? ORDER BY cn, ip LIMIT ?", (org_id, MAX_LIMIT + 1)).fetchall()
    return {"id": org_id, "name": org[0], "truncated": len(rows) > MAX_LIMIT,
            "entries": [{"ip": _ip(ip), "common_name": cn} for ip, cn in rows[:MAX_LIMIT]]}


@app.get("/ip/{ip}", dependencies=[Depends(auth), Depends(require_ready)])
def by_ip(ip: str):
    n = db.ip_to_int(ip)
    if n is None:
        raise HTTPException(400, "invalid IPv4 address")
    rows = db.reader(DB_PATH).execute("SELECT rev_host, first_seen, last_seen FROM hosts WHERE ip=? LIMIT ?", (n, MAX_LIMIT)).fetchall()
    hostnames = [{"hostname": db.unreverse_host(r), "first_seen": db.iso(f), "last_seen": db.iso(l)} for r, f, l in rows]
    return {"ip": ip, "hostnames": sorted(hostnames, key=lambda x: x["hostname"])}
