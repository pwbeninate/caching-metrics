# Content Caching Metrics

HTTP service that receives content caching data from Apple Content Caching servers,
validates it, and stores it in SQLite. No authentication; for local/lab use.

There are two ingest paths, with separate schemas and tables:

| Endpoint | Body | Table | Source |
|---|---|---|---|
| `PUT`/`POST /metrics` | `CacheServerMetricsReport` | `metrics_reports` (+ `metrics_parents`, `metrics_peers`) | The cache itself, via `ManagementStatusTarget` (macOS 27+) |
| `POST /upload` | `ContentCachingInformationResponse` | `uploads` | The MDM [Content Caching Information command](https://developer.apple.com/documentation/devicemanagement/content-caching-information-command) response, forwarded as JSON |

## Run

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    .venv/bin/python serve.py

`serve.py` listens on `0.0.0.0:8000` (HTTP) so other hosts can reach it. Plain
`uvicorn app.main:app` also works but listens on localhost only.
There is no authentication, so anyone who can reach the port can write and read data.

| Variable | Default | |
|---|---|---|
| `CACHING_DB` | `./data/metrics.db` | database path |
| `CACHING_HOST` / `CACHING_PORT` | `0.0.0.0` / `8000` | bind address |
| `CACHING_TLS_CERT` / `CACHING_TLS_KEY` | unset | enable HTTPS (see below); set both or neither |
| `CACHING_TLS_KEY_PASSWORD` | unset | passphrase if the key is encrypted |

## HTTPS (optional)

The cache's reporting settings have no field for a bearer token or any other credential, so
authentication isn't available. HTTPS at least keeps reports private and lets the cache verify
it is talking to your server.

With `ManagementSecurityConfig` unset (`no-cert`), the cache validates the server certificate
against the Mac's built-in trusted roots. A self-signed certificate will be rejected. Either use a
certificate from a CA the cache Macs already trust, or make a private CA and trust it on each cache:

    scripts/make-certs.sh cache-metrics.example.com 192.168.1.10      # hostname, then any IPs
    sudo security add-trusted-cert -d -r trustRoot \
        -k /Library/Keychains/System.keychain certs/ca.pem             # on each caching server
    CACHING_TLS_CERT=certs/server.pem CACHING_TLS_KEY=certs/server.key .venv/bin/python serve.py

The hostname the cache uses in `ManagementStatusTarget` must be one of the names or IPs given to
`make-certs.sh` (they go in the certificate's subjectAltName). The server certificate is valid for
397 days. Regenerate it before then. `certs/` is gitignored. Keep `ca.key` and `server.key` private.

To distribute the CA with MDM instead, send `ca.pem` as a certificate profile.

### Certificate pinning

Pinning replaces the "install the CA on every cache" step. The cache is told which certificate
to trust for this one connection, so nothing is added to its keychain. It takes two declarations: a
certificate asset (`com.apple.asset.credential.certificate`) that the cache downloads, and the
settings declaration with `ManagementSecurityConfig` and `ManagementStatusCertificateReference`.

    python pinning.py --data-url https://<trusted-host>/ca.pem \
        --target-url https://<host>:8000/metrics               # signedByCACert, pins certs/ca.pem

This writes `declarations/asset.certificate.json` and `declarations/content-cache.settings.pinned.json`.
Deliver both through your MDM's declarative management; the settings declaration refers to the asset
by `Identifier`. The asset's identifier is kept stable if you re-run the command.

| `--mode` | Pins | Renewal |
|---|---|---|
| `signedByCACert` (default) | the CA (`certs/ca.pem`); the server cert must be signed by it | Renew the server cert freely. Nothing to redeploy. |
| `specificServerCert` | the server cert (`certs/server.pem`) | Redeploy the asset whenever the server cert changes (397 days). |

Things to know:
- **Host the PEM somewhere the cache already trusts.** The asset's `DataURL` must be `https://`, and
  the cache fetches it with a plain GET (`Authentication: None`) using its normal trust store. Don't host
  it on this service when this service uses your private CA: that's circular. Use your MDM's asset
  hosting or any server with a publicly trusted certificate. A CA certificate is public information.
- The PEM must contain exactly one certificate and no private key; `pinning.py` checks both.
- `Size` and `Hash-SHA-256` are optional asset fields. They're omitted because the repo schema
  doesn't say how the hash is encoded.
- The service's code doesn't change. Pinning only affects what the cache accepts.

A TLS failure shows up on the cache side, as `report-error` in the `content-cache.status`
item. Nothing reaches this server's logs.

## Endpoints

| Method | Path | Notes |
|---|---|---|
| `PUT`, `POST` | `/metrics` | Metrics report. Returns `202`. Both methods are accepted: Apple's declaration docs say PUT, the OpenAPI spec says POST. |
| `GET` | `/metrics?limit=100` | Newest first, all scalar columns (no `raw_json`, no peers/parents). |
| `GET` | `/metrics/{id}` | One report: columns, `parents`, `peers`, and the original `payload`. |
| `POST` | `/upload` | MDM response. Returns `201`. |
| `GET` | `/uploads`, `/uploads/{id}` | Stored MDM responses. Empty unless something posts to `/upload`. |
| `GET` | `/healthz` | |
| `GET` | `/api/caches` | Dashboard API: latest report per cache with a status, plus fleet totals. |
| `GET` | `/api/caches/{guid}` | Dashboard API: latest full report for one cache (columns, `peers`, `parents`, `payload`). |
| `GET` | `/api/caches/{guid}/series?range=1h\|6h\|24h\|7d\|all` | Dashboard API: bucketed time series (at most about 300 points). |
| `GET` | `/` | Redirects to `/dashboard/`. |

Invalid bodies return `422`, and the reason is logged on the server console (failing fields,
content type, first 2000 characters of the body). Bodies over 1 MB return `413`.

Unknown fields are accepted, so new OS fields don't break ingest. The full original JSON is
always kept in `raw_json`.

## Dashboard

Open `http://<host>:8000/dashboard/`. It is plain HTML, CSS and JavaScript served by the same app: no build
step, no npm, no external requests. It has light and dark modes and uses only generic system font keywords.

- **Overview:** how many caches are healthy, fleet cache used, connected clients, bytes served in 24 hours, and a
  table of caches with a status, a cache-used meter, clients, last report and a trend. The "Served to clients" card
  has a split bar showing how much of the last 24 hours came from the caches, from Apple (origin), and from peer and
  parent caches (shown only when there was any).
- **Cache detail** (`#/cache/<guid>?range=24h`): a time-range filter (1 h to all), charts for cache used, clients,
  bytes served by source, requests by requester and CPU load, plus peers, parents, configuration, recent errors
  and the raw latest report. Every chart has a Table view with the numbers behind it. It refreshes every 30 s.
- **Status:** `Not reporting` when the last report is older than the maximum reporting interval (86400 s, 24 hours);
  `Inactive` when it is reporting but `active` is false; otherwise `Healthy`.
- **Traffic charts are empty on an idle cache.** The cache only sends the `bytes*` and `requests*` counters when they
  change, so a cache with no clients shows "No traffic recorded" instead of a flat zero. Counters are per-report
  deltas and are summed per time bucket; gauges (cache used, clients, CPU) are averaged.
- Times are bucketed on when this server received the report, not the cache's own clock.

To see it with data before a real cache has traffic, load synthetic reports into a separate database:

    CACHING_DB=/tmp/demo.db .venv/bin/python scripts/seed_demo.py
    CACHING_DB=/tmp/demo.db .venv/bin/python serve.py

`seed_demo.py` refuses to write to the default `data/metrics.db` unless you pass `--force`.

Like the rest of the service, the dashboard and its API have no authentication.

## Container

`Dockerfile` builds on the public `python:3.14-slim` image with only the runtime dependencies
(`requirements-runtime.txt`). It runs as a non-root user (UID 10001) and keeps the database at
`/data/metrics.db`. With `compose.yaml` that's a named volume, so data survives rebuilds:

    docker compose up -d --build        # http://<host>:8000/dashboard/
    docker compose logs -f
    docker compose down                 # keeps the data; add -v to delete it

Without Compose:

    docker build -t caching-metrics .
    docker run -d --name caching-metrics --restart unless-stopped \
        -p 8000:8000 -v caching-metrics-data:/data caching-metrics

- **Copy the database out** with `docker cp caching-metrics:/data/metrics.db ./metrics.db` (under Compose
  the container is named `<project>-caching-metrics-1`; see `docker compose ps`).
- **HTTPS:** run `scripts/make-certs.sh` on the host, then uncomment the TLS lines in `compose.yaml`. They
  mount only `server.pem` and `server.key` read-only and set `CACHING_TLS_CERT`/`CACHING_TLS_KEY`. With
  `docker run`, add `-v "$PWD/certs/server.pem:/certs/server.pem:ro" -v "$PWD/certs/server.key:/certs/server.key:ro"
  -e CACHING_TLS_CERT=/certs/server.pem -e CACHING_TLS_KEY=/certs/server.key`.
- **On Linux hosts,** bind-mounted files keep their host owner, and `server.key` is mode 600, so UID 10001 can't
  read it. Run `sudo chown 10001 certs/server.key`. A host directory mounted at `/data` instead of the named
  volume must be writable by UID 10001 too. Docker Desktop on macOS presents bind mounts as owned by the
  container user, so neither step is needed there.
- **For x86 servers,** a Mac builds an arm64 image. Build both with
  `docker buildx build --platform linux/amd64,linux/arm64 -t <registry>/caching-metrics --push .`
- The image leaves out tests, `samples/`, `scripts/` and `pinning.py`; run those from a checkout. The demo
  seeder's safety check only recognizes `./data/metrics.db`, so don't point it at the container's database.
- The container health check calls `/healthz` (over HTTPS when TLS is set) every 30 seconds.

## Pointing a cache at it

Caches on macOS 27+ report on their own when the `com.apple.configuration.content-cache.settings`
declaration sets `ManagementStatusTarget`. `declarations/content-cache.settings.json` is a starting
point (it uses `https://`; change it to `http://` if you don't enable TLS): replace `REPLACE_WITH_HOST`, and give it your own `Identifier`/`ServerToken` if your MDM
requires them. Deliver it through your MDM's declarative management. It isn't a `.mobileconfig`.

    "ManagementStatusTarget": "https://<host>:8000/metrics",
    "ManagementReportingInterval": 300

The declaration is `apply: single`, so if a device already has a content-cache settings
declaration, add these keys to that one instead. Apple recommends an HTTPS target (see above).

To confirm it works, check the `content-cache.status` status item (`sending-reports`,
`report-response-code`, `report-error`), or `curl 'localhost:8000/metrics?limit=1'`.

## Database

`metrics_reports` has one column per scalar field of the report (86 columns, snake_case:
`serverGUID` is `server_guid`, `cpuLoad` is `cpu_load`, and so on), generated from the model in
`app/metrics_models.py`. `parents` and `peers` go in `metrics_parents` and `metrics_peers`, one row
per cache, linked by `report_id`. Booleans are stored as 0/1, dates as the ISO 8601 text the cache sent.

Older databases are migrated automatically on first use: missing columns are added and backfilled
from `raw_json`.

Example queries:

    sqlite3 data/metrics.db "select hostname, cache_used, cache_free, connected_clients
                             from metrics_reports order by id desc limit 5"
    sqlite3 data/metrics.db "select address, json_extract(details, '\$.\"cache-size\"')
                             from metrics_peers where report_id = 1"

## Spec notes

- The report schema comes from `openapi/content-cache/metrics_report.json` in the device-management
  repo. Real caches differ from it in places: `peers[].details` is an object (the spec says string),
  so it's accepted as any JSON and stored as text.
- `/upload` models are from Apple's `ContentCachingInformationResponse` docs. Nested dictionaries
  Apple doesn't document are free-form.

## Test

    .venv/bin/pytest                       # service, API, HTTPS launcher, pinning
    node --test tests/js/*.test.mjs        # dashboard: formatting helpers and a render smoke test (Node 20+)

The JS render tests run the real view and chart code against a small fake DOM and check the markup (no `NaN`,
escaped device text, empty states). They don't check layout or styling, so look at the dashboard in a browser.

`samples/` has an example body for each endpoint:

    curl -X PUT  localhost:8000/metrics -H 'content-type: application/json' -d @samples/metrics_report.json
    curl -X POST localhost:8000/upload  -H 'content-type: application/json' -d @samples/sample.json
