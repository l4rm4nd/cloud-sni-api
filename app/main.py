import hmac
import ipaddress
import logging
import os
import re
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query

from . import db, updater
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
    yield


app = FastAPI(title="OSINTIA cloud SNI lookup", lifespan=lifespan)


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


@app.post("/refresh", dependencies=[Depends(auth)], status_code=202)
def refresh():
    if updater.state["running"]:
        return {"status": "already running"}
    threading.Thread(target=updater.run_update, args=(DB_PATH,), daemon=True).start()
    return {"status": "started"}


@app.get("/search", dependencies=[Depends(auth), Depends(require_ready)])
def search(domain: str = Query(..., min_length=3, max_length=253),
           subdomains: bool = True,
           limit: int = Query(1000, ge=1)):
    """Hostnames seen in cloud certificates for `domain` (and its subdomains) with their IPs."""
    d = domain.strip().lower().rstrip(".").removeprefix("*.")
    if not DOMAIN_RE.match(d):
        raise HTTPException(400, "invalid domain")
    limit = min(limit, MAX_LIMIT)
    rev = db.reverse_host(d)
    con = db.reader(DB_PATH)
    # PK range scans: the exact name, plus every key in ["<rev>.", "<rev>/") = all subdomains
    # ('/' is the character right after '.').
    if subdomains:
        rows = con.execute(
            "SELECT rev_host, ip, wildcard, first_seen, last_seen FROM hosts WHERE rev_host = ?1 "
            "OR (rev_host >= ?2 AND rev_host < ?3) LIMIT ?4",
            (rev, rev + ".", rev + "/", limit + 1)).fetchall()
    else:
        rows = con.execute("SELECT rev_host, ip, wildcard, first_seen, last_seen FROM hosts WHERE rev_host = ? LIMIT ?",
                           (rev, limit + 1)).fetchall()
    truncated = len(rows) > limit
    rows = rows[:limit]

    hosts: dict[str, dict] = {}
    ranges: dict[str, set] = {}
    for rev_host, ip, wildcard, first, last in rows:
        name = db.unreverse_host(rev_host)
        h = hosts.setdefault(name, {"hostname": name, "wildcard": False, "first_seen": first, "last_seen": last, "ips": []})
        h["ips"].append({"ip": _ip(ip), "first_seen": db.iso(first), "last_seen": db.iso(last)})
        h["wildcard"] = h["wildcard"] or bool(wildcard)
        h["first_seen"] = min(h["first_seen"], first)
        h["last_seen"] = max(h["last_seen"], last)
        ranges.setdefault(_cidr24(ip), set()).add(name)
    is_shared, parent = shared_info(d)
    for h in hosts.values():
        h["first_seen"], h["last_seen"] = db.iso(h["first_seen"]), db.iso(h["last_seen"])
    return {
        "domain": d,
        # True: `domain` is itself a multi-tenant cloud suffix, hits belong to unrelated customers.
        "shared_suffix": is_shared,
        # Set when `domain` is a tenant name below such a suffix (ownership must be confirmed separately).
        "under_shared_suffix": parent,
        "truncated": truncated,
        "hostnames": sorted(hosts.values(), key=lambda x: x["hostname"]),
        "ranges": [{"cidr": c, "hostnames": sorted(v)} for c, v in sorted(ranges.items())],
    }


@app.get("/ip/{ip}", dependencies=[Depends(auth), Depends(require_ready)])
def by_ip(ip: str):
    n = db.ip_to_int(ip)
    if n is None:
        raise HTTPException(400, "invalid IPv4 address")
    rows = db.reader(DB_PATH).execute("SELECT rev_host, first_seen, last_seen FROM hosts WHERE ip=? LIMIT ?", (n, MAX_LIMIT)).fetchall()
    hostnames = [{"hostname": db.unreverse_host(r), "first_seen": db.iso(f), "last_seen": db.iso(l)} for r, f, l in rows]
    return {"ip": ip, "hostnames": sorted(hostnames, key=lambda x: x["hostname"])}
