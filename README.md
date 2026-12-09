# cloud-sni-api

A small, self-updating Docker service that turns the public
[trickest/cloud](https://github.com/trickest/cloud) dataset into a fast lookup API.

trickest/cloud publishes (roughly weekly) the TLS certificates of every IP in the major cloud
ranges (AWS, GCP, ...) as ~3,200 CSV files. This service mirrors that dataset, indexes it in a
local SQLite database and lets you ask: *"which hostnames in cloud IP space belong to
`example.com`, and on which IPs / ranges?"* - useful for finding subdomains that never show up in DNS-based
enumeration.

It additionally imports the daily SNI scans of [kaeferjaeger.gay](https://kaeferjaeger.gay/?dir=sni-ip-ranges)
(AWS, DigitalOcean, Google, Microsoft, Oracle), which carry hostnames only (no organizations).

<img width="1148" height="551" alt="image" src="https://github.com/user-attachments/assets/805ac5d3-aec9-45a4-a053-548fa2af0d49" />


## How it works

```
GitHub (trickest/cloud) --git fetch--> shallow mirror --parse--> SQLite (WAL) --> HTTP API
```

**Fetching.** A shallow, checkout-less git clone (`--depth 1 --no-checkout`, ~250 MB) is kept in
the data volume. Every run does a `git fetch --depth 1`, so one connection transfers only what
changed instead of ~3,200 HTTP requests. `git ls-tree` yields a blob SHA per CSV, and only
files whose SHA changed are re-imported - a run with no upstream change finishes in seconds.
A broken mirror is detected and re-cloned automatically.

**Parsing.** For every row the certificate common name and all subject alternative DNS names are
indexed together with the scanned IPv4 address. A leading `*.` is stripped and remembered as a
`wildcard` flag; IP-literals and names without a dot are dropped.

**kaeferjaeger.** After the trickest step each run downloads `<provider>/ipv4_merged_sni.txt`
(lines like `1.2.3.4:443 -- [a.example.com *.example.com]`) and streams it into the same tables in
batches. A conditional GET (ETag / Last-Modified) skips a file the server hasn't changed, but the files
are regenerated daily as complete ~1.8 GB downloads, so expect a 30-45 min background import per day. A host/IP pair
already known from trickest is updated and re-assigned to the newest source; pairs missing from a
new file are purged, unless the download was truncated or the file shrank below half. The first
run adds roughly 6 GB to the database. The API keeps serving during imports; `GET /status` shows
`updater.progress` with an overall `percent` and a `status`/`percent` (bytes downloaded) per provider.

**Storage.** SQLite with one `WITHOUT ROWID` table keyed by `(rev_host, ip)`, where `rev_host` is
the hostname with reversed labels (`www.example.com` -> `com.example.www`). A domain and all its
subdomains are therefore one contiguous key range, answered by a single B-tree range scan (no
`LIKE`, no full-text index). A second index serves reverse IP lookups. Expect ~21M rows and
~3 GB on disk.

**First import.** Into an empty database the secondary indexes are dropped, all sources are loaded
in primary-key order, and the indexes are then built once (`updater.progress.phase` = `building indexes`).
This avoids random I/O across a multi-GB B-tree, which otherwise makes the first import take hours on
VPS / network-backed disks. If the container restarts meanwhile, the next run resumes in this mode.
Lookups return `503` until it is done, so the missing indexes are never visible.

**Safe updates.**
- Each changed file is merged in one transaction; readers (WAL) see the old or the new state, never a mix.
- Unchanged entries keep their `first_seen`, only `last_seen` moves forward; entries that disappear upstream are removed.
- The updater refuses to purge when more than half of the known files vanish or the upstream listing is empty.
- When the parsing rules change (`PARSER_VERSION`), all files are re-imported once automatically; `first_seen` is kept.
- Failed files are logged and retried on the next run. The API becomes **ready** once a run finished with at most 1% failed files.
- Until the first import is complete, lookup endpoints return `503` (with progress) instead of partial data. Afterwards updates happen in the background while the old data keeps being served.

## Run it

```bash
export CLOUD_SNI_API_KEY=$(openssl rand -hex 32)
docker compose up -d --build
docker logs -f cloud-sni-api     # first import: ~7 min for trickest (3,210 files), then ~30 min for kaeferjaeger
```

`docker-compose.yml` in this repo publishes the API on `127.0.0.1:9876` and stores data in the
named volume `cloud-sni-data`. Use a named volume (or `chown 10001` a bind mount): the container
runs as unprivileged uid 10001.

## Web UI

The same container also serves a small web UI from [`frontend/`](frontend) (no CDN, strict CSP; Bootstrap 5,
jQuery and DataTables are vendored in [`frontend/vendor/`](frontend/vendor)) on port 8081 at
**http://127.0.0.1:8081**. It supports domain, IP and organization lookups, subdomain/max-age/limit options and
pagination. Results are shown in sortable DataTables with global and per-column filters and Copy / Excel
export buttons; clicking an IP looks it up, clicking an organization lists its IPs. The layout is responsive
(on phones, table rows become labelled cards with a sort dropdown), has a light/dark/auto theme toggle and
shows dataset totals from `/stats`; press `/` to focus the search box.

- **API key is server-side:** the browser only talks to the UI server, which forwards GET requests for
  `/search`, `/orgs`, `/org/{id}`, `/ip/{ip}`, `/stats` and `/health` to the API on loopback and adds `API_KEY`.
  The key never reaches the browser, and no CORS setup is needed.
- **No login:** anyone who can reach port 8081 can run lookups. Compose publishes it on `127.0.0.1` only;
  to expose it, put a reverse proxy with authentication in front of it.
- **Settings:** `WEB_PORT` (default `8081`) changes the port, `WEB_ENABLED=0` turns the UI off.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `API_KEY` | *(empty = no auth)* | Shared secret, sent as `X-API-Key` or `Authorization: Bearer`. |
| `UPDATE_INTERVAL_HOURS` | `12` | Update check interval. kaeferjaeger refreshes daily, trickest weekly (Thursdays ~02:00 UTC); both are checked every run and unchanged sources cost almost nothing, so `12`–`24` is right. |
| `SHARED_SUFFIXES_EXTRA` | *(empty)* | Extra comma-separated multi-tenant suffixes to flag (see below). |
| `MAX_RESULTS` | `5000` | Hard cap for results per request. |
| `WEB_PORT` / `WEB_ENABLED` | `8081` / `1` | Built-in web UI port; `WEB_ENABLED=0` disables it. |
| `CORS_ORIGINS` | *(empty = CORS off)* | Comma-separated browser origins allowed to call the API (GET only). |
| `DB_PATH` | `/data/cloud-sni.db` | SQLite file. |
| `DB_CACHE_MB` | `256` | Page cache of the importer's DB connection. Keep it well below the container memory limit (`mem_limit: 1024m` in compose). |
| `SQLITE_TMPDIR` | `<DB_PATH dir>/tmp` | Temp space for SQLite sorts (index builds need ~1–2 GB); defaults to the data volume because `/tmp` is a small tmpfs. |
| `REPO_DIR` | `/data/repo` | Location of the git mirror. |
| `TRICKEST_REPO_URL` / `TRICKEST_BRANCH` / `TRICKEST_DIR` | trickest/cloud / `main` / `ssl` | Upstream source. |
| `GIT_TIMEOUT` | `1800` | Seconds before a git operation is aborted. |
| `KJ_PROVIDERS` | `amazon,digitalocean,google,microsoft,oracle` | kaeferjaeger.gay SNI scans (`<provider>/ipv4_merged_sni.txt`) imported after each update; empty disables. They total ~1.8 GB and grow the DB by roughly 3x that, so plan ~6 GB of disk. Files are streamed in batches and skipped via ETag/Last-Modified when unchanged. |
| `KJ_BASE_URL` / `KJ_BATCH_LINES` | `https://kaeferjaeger.gay/sni-ip-ranges` / `200000` | Source base URL and import batch size (memory vs. commit frequency). |
| `DISABLE_UPDATER` | - | Set to `1` to serve only (no background updates). |

Run a single worker (the default): the updater thread lives in the API process and SQLite has one writer.

## API

All endpoints except `/health` require the API key.

### `GET /search?domain=example.com&subdomains=true&limit=1000&cursor=&max_age_days=`

Hostnames seen in cloud certificates for the domain (and its subdomains), with their IPs.

```json
{
  "domain": "example.com",
  "shared_suffix": false,
  "under_shared_suffix": null,
  "truncated": false,
  "next_cursor": null,
  "hostnames": [
    {
      "hostname": "api.example.com",
      "wildcard": false,
      "first_seen": "2026-12-04T14:14:16+00:00",
      "last_seen": "2026-12-11T02:30:41+00:00",
      "ips": [{"ip": "3.120.1.2", "first_seen": "...", "last_seen": "..."}]
    }
  ],
  "ranges": [{"cidr": "3.120.1.0/24", "hostnames": ["api.example.com"]}]
}
```

- **Matching is label-based.** `example.com` returns `example.com` and `*.example.com`
  names, but never `notexample.com` or `example.com.evil.com`. `subdomains=false` returns the exact name only.
- **Wildcards.** `*.foo.example.com` is stored as `foo.example.com`. `wildcard: true` means the name
  was **only ever seen as a wildcard** - it is *not* proof that `foo.example.com` exists as a host, but
  a good brute-force target. If the same name also appears literally (e.g. a certificate for both
  `foo.example.com` and `*.foo.example.com`), `wildcard` is `false`: the host is confirmed. A leading `*.`
  in the query is ignored.
- **Ranges** are the /24 around each IP; the dataset carries no provider information.
- **`first_seen` / `last_seen`** are when *this service* first imported / last re-confirmed the entry in
  an updated CSV (not when trickest scanned it). A file that upstream stops updating therefore ages out.
  Hostname-level values span all its IPs.
- **Pagination.** Results are ordered by hostname. When `truncated` is `true`, request the next page with
  `cursor=<next_cursor>`; pages always contain whole hostnames. `limit` is capped at `MAX_RESULTS`.
- **Freshness.** `max_age_days=N` drops entries whose `last_seen` is older than N days, measured from the
  last completed sync. Use it to ignore stale data from ranges that are no longer being scanned.

#### Shared cloud suffixes

Names directly under multi-tenant suffixes (`onmicrosoft.com`, `azurewebsites.net`,
`amazonaws.com`, `herokuapp.com`, ... see [`app/shared_suffixes.py`](app/shared_suffixes.py))
belong to arbitrary customers. Nothing is filtered, but the response tells you:

- `shared_suffix: true` - the searched domain *is* such a suffix; hits belong to unrelated tenants.
- `under_shared_suffix: "onmicrosoft.com"` - the searched name is a tenant below such a suffix
  (e.g. `contoso.onmicrosoft.com`); verify ownership before treating hits as in-scope.

### `GET /orgs?q=carexpert&limit=25`

Fuzzy search over the certificate Organization field (case-insensitive substring match via SQLite FTS5 trigram;
every word of `q` needs 3+ characters and must occur in the name). Returns
`{"results": [{"id", "name", "entries"}]}`, best match first.

### `GET /org/{id}`

IPs and certificate common names recorded for one organization: `{"id", "name", "truncated", "entries": [{"ip", "common_name"}]}`.

### `GET /ip/{ipv4}`

Hostnames seen on an IP: `{"ip": "...", "hostnames": [{"hostname", "first_seen", "last_seen"}]}`.

### `GET /stats`

Dataset totals shown on the dashboard: `{"files", "entries", "hostnames", "ips", "organizations", "last_update"}`.
Computed once after each import (empty until the first import after upgrading finishes).

### `GET /status`

File/row counts, `ready`, last update timestamps and updater state (`running`, `progress`, `last_error`, `last_summary`).

### `POST /refresh`

Triggers an update now (returns `202`).

### `GET /health`

Unauthenticated; `status` is `importing` until the first import has completed, then `ok`.

```bash
curl -s -H "X-API-Key: $CLOUD_SNI_API_KEY" "http://127.0.0.1:9876/search?domain=example.com" | jq
```

## Notes

- Data is public certificate data from trickest/cloud; respect its [license](https://github.com/trickest/cloud/blob/main/LICENSE).
- IPv4 only, as in the upstream dataset.
- No TLS in the service itself - put it behind a reverse proxy or keep it on an internal network.
