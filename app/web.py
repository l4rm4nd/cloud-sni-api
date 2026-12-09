"""Built-in web UI on its own port (default 8081), served from the same container as the API.

The browser only talks to this server. Lookup requests go to `/api/...`, which is forwarded
(GET only, allow-listed endpoints) to the API on loopback with the API key added server-side,
so the key never reaches the browser. Anyone who can reach this port can therefore use the
lookups: publish it only where that is acceptable (compose binds it to 127.0.0.1) or put an
authenticating reverse proxy in front of it.
"""
import logging
import os
import re
import threading
import urllib.error
import urllib.request

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

log = logging.getLogger("web")

WEB_PORT = int(os.getenv("WEB_PORT", "8081"))
API_PORT = int(os.getenv("API_PORT", "8080"))
STATIC_DIR = os.getenv("WEB_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend"))
ALLOWED = re.compile(r"^(?:search|orgs|org/\d+|ip/[0-9.]{7,15}|stats|health)$")
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def create_app(api_key: str) -> FastAPI:
    web = FastAPI(title="cloud-sni web UI", docs_url=None, redoc_url=None, openapi_url=None)

    @web.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp

    @web.get("/api/{path:path}")
    def proxy(path: str, request: Request):
        if not ALLOWED.match(path):
            return Response('{"detail":"not found"}', 404, media_type="application/json")
        url = f"http://127.0.0.1:{API_PORT}/{path}"
        if request.url.query:
            url += "?" + request.url.query
        req = urllib.request.Request(url, headers={"X-API-Key": api_key} if api_key else {})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return Response(r.read(), r.status, media_type="application/json", headers={"Cache-Control": "no-store"})
        except urllib.error.HTTPError as e:
            return Response(e.read(), e.code, media_type="application/json", headers={"Cache-Control": "no-store"})
        except (urllib.error.URLError, TimeoutError):
            return Response('{"detail":"API unreachable"}', 502, media_type="application/json")

    if os.path.isdir(STATIC_DIR):
        web.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")
    else:
        log.warning("web UI directory %s not found, serving no UI", STATIC_DIR)
    return web


def start(api_key: str) -> None:
    """Run the UI server in a daemon thread next to the API (disable with WEB_ENABLED=0)."""
    if os.getenv("WEB_ENABLED", "1") == "0":
        return
    config = uvicorn.Config(create_app(api_key), host="0.0.0.0", port=WEB_PORT, log_level="warning")
    threading.Thread(target=uvicorn.Server(config).run, name="web-ui", daemon=True).start()
    log.info("web UI listening on :%d", WEB_PORT)
