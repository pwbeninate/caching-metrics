# Content Caching Metrics

HTTP service that receives content caching data from Apple Content Caching servers,
validates it, and stores it in Postgres. The dashboard and every read API need a sign-in
(OpenID Connect, built for Microsoft Entra ID).

A cache can't send a credential, so each registered cache reports to its own secret URL,
`/ingest/<token>`, and the token in the path is the credential (see "Registering a cache").

| Endpoint | Body | Table | Source |
|---|---|---|---|
| `PUT`/`POST /ingest/<token>` | `CacheServerMetricsReport` | `metrics_reports` (+ `metrics_parents`, `metrics_peers`) | A registered cache, via `ManagementStatusTarget` (macOS 27+) |
| `PUT`/`POST /metrics` | `CacheServerMetricsReport` | same | Any cache, no token. **Off** unless `CACHING_OPEN_INGEST=1`; local development only |
| `POST /upload` | `ContentCachingInformationResponse` | `uploads` | The MDM [Content Caching Information command](https://developer.apple.com/documentation/devicemanagement/content-caching-information-command) response, forwarded as JSON. **Off** unless `UPLOAD_API_KEY` is set |

## Run

It needs Python 3.12+ (managed by [uv](https://docs.astral.sh/uv/), which installs 3.14 from
`.python-version`) and a Postgres database. The quickest database is a container:

    docker run -d --name caching-pg -e POSTGRES_PASSWORD=caching -e POSTGRES_DB=caching \
        -p 127.0.0.1:5432:5432 -v caching-pg:/var/lib/postgresql postgres:18
    export DATABASE_URL=postgresql://postgres:caching@127.0.0.1:5432/caching

    uv sync                          # creates .venv from uv.lock
    uv run alembic upgrade head      # create or update the tables
    AUTH_DISABLED=1 uv run python serve.py     # no sign-in, for local development; see "Sign-in"

`serve.py` listens on `0.0.0.0:8000` (HTTP) so other hosts can reach it. Plain
`uvicorn app.main:app` also works but listens on localhost only.
Reports are accepted only from registered caches, through their tokens. Reading them needs a
sign-in, unless `AUTH_DISABLED=1` is set.

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | required | `postgresql://user:password@host:port/dbname` |
| `DATABASE_URL_UNPOOLED` | unset | direct connection for migrations, when `DATABASE_URL` goes through a pooler (Neon sets both) |
| `CACHING_DB_POOL_SIZE` | `5` | most database connections one process opens |
| `CACHING_HOST` / `CACHING_PORT` | `0.0.0.0` / `8000` | bind address |
| `CACHING_TLS_CERT` / `CACHING_TLS_KEY` | unset | enable HTTPS (see below); set both or neither |
| `CACHING_TLS_KEY_PASSWORD` | unset | passphrase if the key is encrypted |
| `CACHING_OPEN_INGEST` | unset | `1` turns on `PUT`/`POST /metrics` without a token, for development. Ignored on Vercel. |
| `UPLOAD_API_KEY` | unset | turns on `POST /upload` for callers sending `Authorization: Bearer <key>` |
| `CRON_SECRET` | unset | turns on the scheduled jobs under `/internal/jobs/` for callers sending `Authorization: Bearer <secret>` (Vercel Schedules do). At least 16 random characters: `openssl rand -hex 32`. See "Retention". |
| `RETENTION_PAYLOAD_DAYS` / `RETENTION_DAYS` | `30` / `180` | retention: clear a report's original JSON after this many days / delete the report after this many |
| `LOG_FORMAT` | `json` on Vercel, else plain | `json` writes the app's log lines as JSON, one per line, with the request id |

## Sign-in (Microsoft Entra ID)

Everything except `/healthz`, `/auth/*` and the ingest routes (`PUT`/`POST /ingest/*`, `/metrics`, `POST /upload`)
needs a signed-in user. That includes the dashboard, `/api/*`, `GET /metrics`, `/uploads` and the API docs. Pages
send the browser to sign in and come back to the same view afterwards; API calls without a session get `401`.
Sign-in is OpenID Connect with PKCE. The session is a signed, `HttpOnly`, `Secure`, `SameSite=Lax` cookie,
so nothing is stored on the server, and it lasts `SESSION_MAX_HOURS`.

Use two app registrations in your tenant: one for production, one for development (your computer and
Vercel previews). Production then lists only its own redirect URI, and each has its own secret. Entra
matches redirect URIs exactly and takes no wildcards, so each host you sign in on needs its URI listed:

| Where | Registration | Redirect URI (type **Web**) | Settings go in |
|---|---|---|---|
| Production | prod | `https://metrics.example.com/auth/callback` (your `PUBLIC_BASE_URL`) | Vercel, *Production* environment |
| Vercel previews | dev | `https://<project>-git-<branch>-<team>.vercel.app/auth/callback`, per branch, when you want to sign in there | Vercel, *Preview* environment |
| Your computer | dev | `http://localhost:8000/auth/callback` | `.env` |

Don't register a `*.vercel.app` URL for production: it changes if you ever move hosts, and the caches'
declarations already depend on your own domain. To find a preview's exact URI, sign in there once:
Entra's error (AADSTS50011) shows the URI it was sent; add that to the dev registration.

For each registration, in the [Entra admin center](https://entra.microsoft.com):

1. **App registrations → New registration.** A name such as *Caching Metrics* or *Caching Metrics (dev)*;
   *Accounts in this organizational directory only*; the redirect URI(s) above. Leave *ID tokens* (implicit
   and hybrid flows) unchecked and *Allow public client flows* off: the app uses the authorization code flow.
2. **Certificates & secrets → New client secret.** Copy its value for `OIDC_CLIENT_SECRET`. Secrets expire
   (24 months at most), so put the date in your calendar. In Vercel, mark it *Sensitive*.
3. **App roles → Create app role:** display name *Dashboard user*, allowed member types *Users/Groups*,
   value `dashboard.user`. Use the same value in both registrations.
4. **Enterprise applications →** your app **→ Properties:** set *Assignment required* to **Yes**. Then
   **Users and groups → Add user/group:** add yourself (and anyone else) with the *Dashboard user* role.
   With assignment required, Entra itself refuses everyone else (AADSTS50105); the app checks the role as
   well. Assigning a group instead of individual users needs Entra ID P1.

Give each environment its own `SESSION_SECRET`.

| Variable | |
|---|---|
| `OIDC_ISSUER` | `https://login.microsoftonline.com/<tenant-id>/v2.0` (Overview page: *Directory (tenant) ID*). Multi-tenant issuers (`/common`, `/organizations`) are refused. |
| `OIDC_CLIENT_ID` | *Application (client) ID* |
| `OIDC_CLIENT_SECRET` | the secret from step 2 |
| `AUTH_REQUIRED_ROLE` | `dashboard.user`, the role from step 3 |
| `AUTH_ALLOWED_EMAILS` | optional: comma-separated addresses, matched against `email`, else `preferred_username`. With a role set too, a user needs both. Entra sends `email` for members of your tenant only if you add it as an optional claim, so without that this matches the sign-in name (UPN). |
| `SESSION_SECRET` | `openssl rand -hex 32`. Changing it signs everyone out. |
| `PUBLIC_BASE_URL` | e.g. `https://metrics.example.com`. Builds the redirect URI and is the only origin accepted on `POST`s. A sign-in started on any other host (the `*.vercel.app` URL, `127.0.0.1`) is sent here first. **Required on Vercel production.** On a Vercel preview, leave it unset: it defaults to the branch URL (`https://$VERCEL_BRANCH_URL`). Elsewhere, without it, both come from the request's host. Locally: `http://localhost:8000`. |
| `SESSION_MAX_HOURS` | default `12` |
| `AUTH_DISABLED` | `1` turns sign-in off for local development. Ignored on Vercel (when `VERCEL` is set). |

`serve.py` refuses to start when these are incomplete. If the server runs anyway (on Vercel there's no
`serve.py`), signed-in pages answer `500` with the reason in the logs, and ingest keeps working.

Access is checked again on every request against the current settings, so changing `AUTH_REQUIRED_ROLE` or
`AUTH_ALLOWED_EMAILS` takes effect at once. A role removed in Entra takes effect at that person's next
sign-in, because it reaches the app in the sign-in token. Rotate `SESSION_SECRET` to end every session now.

## HTTPS (optional)

The cache's reporting settings have no field for a bearer token or any other credential, so the
ingest endpoints can't require one. HTTPS at least keeps reports private and lets the cache verify
it is talking to your server.

With `ManagementSecurityConfig` unset (`no-cert`), the cache validates the server certificate
against the Mac's built-in trusted roots. A self-signed certificate will be rejected. Either use a
certificate from a CA the cache Macs already trust, or make a private CA and trust it on each cache:

    scripts/make-certs.sh cache-metrics.example.com 192.168.1.10      # hostname, then any IPs
    sudo security add-trusted-cert -d -r trustRoot \
        -k /Library/Keychains/System.keychain certs/ca.pem             # on each caching server
    CACHING_TLS_CERT=certs/server.pem CACHING_TLS_KEY=certs/server.key uv run python serve.py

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
        --target-url https://<host>:8000/ingest/<token>        # signedByCACert, pins certs/ca.pem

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
| `PUT`, `POST` | `/ingest/{token}` | Metrics report from a registered cache. Returns `202`; `404` for an unknown or revoked token (or cache); `409` when the report's `serverGUID` isn't the cache's. Both methods are accepted: Apple's declaration docs say PUT, the OpenAPI spec says POST. |
| `PUT`, `POST` | `/metrics` | Metrics report without a token. `404` unless `CACHING_OPEN_INGEST=1`. |
| `GET` | `/metrics?limit=100` | Newest first, all scalar columns (no `payload`, no peers/parents). |
| `GET` | `/metrics/{id}` | One report: columns, `parents`, `peers`, and the original `payload`. |
| `POST` | `/upload` | MDM response. Returns `201`. `404` unless `UPLOAD_API_KEY` is set; `401` without that key as a bearer token. |
| `GET` | `/uploads`, `/uploads/{id}` | Stored MDM responses. Empty unless something posts to `/upload`. |
| `GET` | `/healthz` | |
| `POST` | `/internal/jobs/retention` | Retention, run daily by Vercel Schedules. `404` unless `CRON_SECRET` is set; `401` without it as a bearer token. |
| `GET` | `/api/caches` | Dashboard API: every active registered cache with its latest report and a status (`never` if it hasn't reported), plus fleet totals. |
| `GET` | `/api/caches/{id}` | Dashboard API: latest full report for one cache by registry id (columns, `peers`, `parents`, `payload`, and `cache`: its name and status). `404` if it hasn't reported. |
| `GET` | `/api/caches/{id}/series?range=1h\|6h\|24h\|7d\|all` | Dashboard API: bucketed time series (at most about 300 points). |
| `GET` | `/api/registry` | Registered caches with their tokens (when issued, last used, revoked; never the tokens). |
| `POST` | `/api/registry` | Register a cache: `{"name", "notes"}`. Returns `201` with its first token's `target_url` and `declaration`, once. |
| `PATCH` | `/api/registry/{id}` | Rename, or change the notes. |
| `POST` | `/api/registry/{id}/tokens` | Issue another token (to rotate). Returns `target_url` and `declaration`, once. |
| `POST` | `/api/registry/{id}/tokens/{token_id}/revoke` | Revoke one token. |
| `POST` | `/api/registry/{id}/revoke` | Revoke the cache: none of its tokens work any more. Its reports are kept. |
| `GET` | `/` | Redirects to `/dashboard/`. |
| `GET` | `/auth/login?next=`, `/auth/callback` | Sign-in. `next` must be a path on this site. |
| `POST` | `/auth/logout` | Ends the session. Same-origin requests only. |
| `GET` | `/auth/me` | The signed-in user's name, or `401`. |

Everything except `/healthz`, `/auth/*`, the ingest routes (`PUT`/`POST /ingest/*`, `/metrics` and
`POST /upload`) and `POST /internal/jobs/*`, which check their own credential or are off, needs a sign-in
(see "Sign-in"). The `/api/registry` changes also have to come from the dashboard's own origin.
`/docs`, `/redoc` and `/openapi.json` are off in Vercel production.

Invalid bodies return `422`, and the reason is logged on the server console (failing fields,
content type, first 2000 characters of the body). The app's own log lines never include an ingest
token; the web server's access log (and Vercel's request log) does show the path. Bodies over 1 MB return `413`.

Unknown fields are accepted, so new OS fields don't break ingest. The full original JSON is kept in
`payload` until retention clears it.

Every response carries a strict `Content-Security-Policy` (`default-src 'self'`, `frame-ancestors 'none'`;
not on `/docs` and `/redoc`, which load from a CDN), `X-Content-Type-Options: nosniff`,
`Referrer-Policy: same-origin` and `X-Frame-Options: DENY`, plus `Strict-Transport-Security` over HTTPS.
`Referrer-Policy` isn't `no-referrer` because browsers then send `Origin: null` on same-origin `POST`s,
which the sign-in's cross-site check would refuse.

Each response's `X-Request-ID` is Vercel's request id (`x-vercel-id`) or a random one, and the app's log
lines for that request carry it. With `LOG_FORMAT=json` (the default on Vercel) those lines are JSON, on
stderr. Vercel's runtime logs label every line from the app `info`, so filter on the JSON `level` field
instead (search the logs for `"level": "warning"`).

## Dashboard

Open `http://<host>:8000/dashboard/`. It is plain HTML, CSS and JavaScript served by the same app: no build
step, no npm, no external requests. It has light and dark modes and uses only generic system font keywords.

- **Overview:** how many caches are healthy, fleet cache used, connected clients, bytes served in 24 hours, and a
  table of the registered caches with a status, a cache-used meter, clients, last report and a trend. A cache
  registered but not yet heard from is listed as `Never reported`; revoked caches aren't listed. The "Served to clients" card
  has a split bar showing how much of the last 24 hours came from the caches, from Apple (origin), and from peer and
  parent caches (shown only when there was any).
- **Cache detail** (`#/cache/<id>?range=24h`): what's in the cache by content type (iCloud, iOS Software, Movies…,
  from the latest report's `cacheDetails`), a time-range filter (1 h to all), a split bar of where the range's served
  bytes came from (this cache, Apple, parent, peer), charts for cache used, clients, bytes served by source, requests
  by requester and CPU load, plus peers, parents, configuration, recent errors and the raw latest report. Every chart
  has a Table view with the numbers behind it. It refreshes every 30 s.
- **Manage caches** (`#/registry`): register caches, copy a new cache's URL and declaration, issue and revoke
  tokens, rename and revoke caches. See "Registering a cache". This page doesn't auto-refresh.
- **Status:** `Not reporting` when the last report is older than the maximum reporting interval (86400 s, 24 hours);
  `Inactive` when it is reporting but `active` is false; otherwise `Healthy`.
- **Traffic charts are empty on an idle cache.** The cache only sends the `bytes*` and `requests*` counters when they
  change, so a cache with no clients shows "No traffic recorded" instead of a flat zero. Counters are per-report
  deltas and are summed per time bucket; gauges (cache used, clients, CPU) are averaged.
- Times are bucketed on when this server received the report, not the cache's own clock.

To see it with data before a real cache has traffic, load synthetic reports into a separate database:

    docker exec caching-pg createdb -U postgres caching_demo
    DATABASE_URL=postgresql://postgres:caching@127.0.0.1:5432/caching_demo uv run python scripts/seed_demo.py
    DATABASE_URL=postgresql://postgres:caching@127.0.0.1:5432/caching_demo uv run python serve.py

`seed_demo.py` applies migrations itself, and refuses any database whose name doesn't end in `_demo`
unless you pass `--force`. Its caches are registered by their serverGUID, with no tokens.

The header shows who is signed in, with a **Sign out** button.

## Container

`Dockerfile` builds on the public `python:3.14-slim` image with only the locked runtime dependencies
from `uv.lock` (no test tools) and runs as a non-root user (UID 10001). `compose.yaml` runs it with a
Postgres 18 container whose data is on a named volume, so it survives rebuilds. The app container
applies migrations each time it starts. It reads the sign-in settings from a `.env` file next to
`compose.yaml` (gitignored) and won't start without them, or `AUTH_DISABLED=1`. Postgres isn't published
to the host; set `POSTGRES_PASSWORD` in `.env` anyway.

    docker compose up -d --build        # http://<host>:8000/dashboard/
    docker compose logs -f
    docker compose down                 # keeps the data; add -v to delete it

Without Compose, give it any Postgres and run the migrations once before starting it:

    docker build -t caching-metrics .
    docker run --rm -e DATABASE_URL=postgresql://... caching-metrics alembic upgrade head
    docker run -d --name caching-metrics --restart unless-stopped \
        -p 8000:8000 -e DATABASE_URL=postgresql://... caching-metrics

- **Back up the database** with `docker compose exec db pg_dump -U caching caching > backup.sql`.
- **HTTPS:** run `scripts/make-certs.sh` on the host, then uncomment the TLS lines in `compose.yaml`. They
  mount only `server.pem` and `server.key` read-only and set `CACHING_TLS_CERT`/`CACHING_TLS_KEY`. With
  `docker run`, add `-v "$PWD/certs/server.pem:/certs/server.pem:ro" -v "$PWD/certs/server.key:/certs/server.key:ro"
  -e CACHING_TLS_CERT=/certs/server.pem -e CACHING_TLS_KEY=/certs/server.key`.
- **On Linux hosts,** bind-mounted files keep their host owner, and `server.key` is mode 600, so UID 10001 can't
  read it. Run `sudo chown 10001 certs/server.key`. Docker Desktop on macOS presents bind mounts as owned by
  the container user, so that step isn't needed there.
- **For x86 servers,** a Mac builds an arm64 image. Build both with
  `docker buildx build --platform linux/amd64,linux/arm64 -t <registry>/caching-metrics --push .`
- The image leaves out tests, `samples/`, `scripts/` and `pinning.py`; run those from a checkout.
- The container health check calls `/healthz` (over HTTPS when TLS is set) every 30 seconds.

## Registering a cache

Each cache gets its own secret ingest URL, `https://<host>/ingest/<64 hex characters>`, from **Manage caches**
on the dashboard. Only a SHA-256 hash of the token is stored, so the URL is shown once, when it's issued.

1. **Register it.** Manage caches → give it a name → **Register and get its URL**. Copy the URL, or the whole
   declaration, before you leave the page.
2. **Deliver the declaration** to that one Mac with Jamf Pro's declarative management (it isn't a
   `.mobileconfig`). It's a `com.apple.configuration.content-cache.settings` declaration:

       {
         "Type": "com.apple.configuration.content-cache.settings",
         "Identifier": "<this cache's own UUID>",
         "ServerToken": "<new for each token>",
         "Payload": {
           "ManagementStatusTarget": "https://<host>/ingest/<token>",
           "ManagementReportingInterval": 300
         }
       }

   The declaration is `apply: single`: if the Mac already has a content-cache settings declaration, add the two
   `Payload` keys to that one instead. The `Identifier` stays the same for a cache, so a new token's declaration
   replaces the old one.
3. **Check it.** Its first report links the entry to the cache's `serverGUID`, and it shows up on the overview.
   On the Mac, the `content-cache.status` status item (`sending-reports`, `report-response-code`,
   `report-error`) should show `202`.

After the first report, that cache's tokens only accept reports carrying its `serverGUID`; anything else gets
`409` and is logged. (If the cache is reset and gets a new `serverGUID`, register it again.)

**Rotating a token:** **New token** on the cache's row, deliver the new declaration, wait until the new token
shows a "last used" time, then **Revoke** the old token. Both work in between.

**If a URL leaks,** revoke that token. A token only lets someone send reports for that one cache.
**Revoke** on a cache stops all of its tokens for good; its reports stay.

**Existing data:** `scripts/import_sqlite.py` and the `0002` migration register a cache for each `serverGUID`
they find, with no token. Issue those caches a token instead of registering them again.

**Testing on a Vercel preview:** Vercel Deployment Protection (Standard Protection) covers the project's
`*.vercel.app` URLs, including a preview's branch URL, and answers before the app does. A cache can't sign in
to Vercel, so a plain preview URL gets `401` (and the dashboard warns you when it issues one). To let caches
through:

1. In the Vercel project, open **Settings → Deployment Protection → Protection Bypass for Automation** and
   add a secret. Vercel gives it to deployments as `VERCEL_AUTOMATION_BYPASS_SECRET`.
2. Redeploy the preview, then issue the token. Its URL ends in `?x-vercel-protection-bypass=<secret>`, the
   form Vercel accepts from clients that can't send headers.

That secret opens every protected deployment of the project to whoever has it, so keep preview declarations
as private as the token. (Dashboard pages still need Entra sign-in.) Production reports to its custom domain,
which Standard Protection doesn't cover, so production URLs never carry the secret.

**Self-hosted over HTTPS with your own CA:** the declaration also needs `ManagementSecurityConfig` (see
"Certificate pinning"). `declarations/content-cache.settings.json` is an example to start from.

**Local development without tokens:** set `CACHING_OPEN_INGEST=1` and point a cache (or `curl`) at
`/metrics`. Each new `serverGUID` there is registered automatically.

## Database

`metrics_reports` has one column per scalar field of the report (86 columns, snake_case:
`serverGUID` is `server_guid`, `cpuLoad` is `cpu_load`, and so on), named and typed from the model in
`app/metrics_models.py`. `parents` and `peers` go in `metrics_parents` and `metrics_peers`, one row
per cache, linked by `report_id` (deleting a report deletes them). Integers are `bigint` (byte counters
pass 2 GiB), booleans are `boolean`, dates are the ISO 8601 text the cache sent, `received_at` is a
`timestamptz`, and the original report is in `payload` (`jsonb`; `null` once retention clears it). Each report's `cache_id` is the
registered cache it came from.

`caches` is the registry: name, notes, the `server_guid` its first report bound it to, `active` or `revoked`,
and the `declaration_id` used as its declarations' `Identifier`. `cache_tokens` holds each token's SHA-256
hash, when it was issued and last used, and when it was revoked.

The schema is created by the migrations in `migrations/` (Alembic), never at request time. When a field
is added to the model, add a migration for its column (`uv run alembic revision -m "..."`);
`tests/test_schema.py` fails until the two match.

On Vercel, every deployment runs `alembic upgrade head` during its build (`[tool.vercel.scripts]` in
`pyproject.toml`), and a failed migration fails the deployment. A preview gets its own Neon branch and
migrates that; a production build migrates the production database while the previous deployment is still
serving, so a migration must not break the code that's live (add columns and tables; drop them in a later
release).

Example queries:

    psql "$DATABASE_URL" -c "select hostname, cache_used, cache_free, connected_clients
                             from metrics_reports order by id desc limit 5"
    psql "$DATABASE_URL" -c "select address, (details::jsonb)->'cache-size'
                             from metrics_peers where report_id = 1"
    psql "$DATABASE_URL" -c "select payload->>'buildVersion' from metrics_reports order by id desc limit 1"

### Retention

At 5-minute reports, one cache adds about 290 rows a day. A daily job keeps that in check:

- reports older than `RETENTION_PAYLOAD_DAYS` (30) lose their original JSON (`payload` becomes `null`).
  Their columns, peers and parents stay, so the charts don't change;
- reports and MDM uploads older than `RETENTION_DAYS` (180) are deleted, with their peers and parents.

`vercel.json` schedules it as `POST /internal/jobs/retention` at 08:00 UTC (give or take Hobby's 15-minute
jitter). Vercel sends `Authorization: Bearer $CRON_SECRET`, so set `CRON_SECRET` in the project's
environment variables; without it the route is off and the run fails with `404`. Running it again does no
harm. Run it by hand from the project's **Schedules** page (**Run Schedule**), with
`vercel schedules invoke retention`, or:

    curl -X POST -H "Authorization: Bearer $CRON_SECRET" https://<host>/internal/jobs/retention

New schedules start active in production and inactive on preview branches; enable one there with
`vercel schedules enable retention --git-branch <branch>`.

### Moving from the SQLite version

Versions before Postgres kept everything in `data/metrics.db`. Copy it over once:

    DATABASE_URL=postgresql://... uv run python scripts/import_sqlite.py data/metrics.db

Each report is replayed from its original JSON through the normal insert code, keeping when it arrived.
The script applies migrations first, opens the SQLite file read-only, and refuses to add to a database that
already has reports unless you pass `--append`.

## Spec notes

- The report schema comes from `openapi/content-cache/metrics_report.json` in the device-management
  repo. Real caches differ from it in places: `peers[].details` is an object (the spec says string),
  so it's accepted as any JSON and stored as text.
- `/upload` models are from Apple's `ContentCachingInformationResponse` docs. Nested dictionaries
  Apple doesn't document are free-form.

## Test

    docker run -d --rm --name cm-pg-test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=caching_test \
        -p 127.0.0.1:55432:5432 postgres:18          # throwaway database for the tests
    uv run pytest                                    # service, API, schema, importer, HTTPS launcher, pinning
    node --test tests/js/*.test.mjs                  # dashboard: formatting helpers and a render smoke test (Node 20+)

The Python tests empty their database before each test. `TEST_DATABASE_URL` points them elsewhere; they
refuse a database whose name doesn't contain `test`.

GitHub Actions (`.github/workflows/test.yml`) runs both on every push and pull request, against a
`postgres:18` service.

The JS render tests run the real view and chart code against a small fake DOM and check the markup (no `NaN`,
escaped device text, empty states). They don't check layout or styling, so look at the dashboard in a browser.

`samples/` has an example body for each endpoint:

    curl -X PUT  localhost:8000/ingest/<token> -H 'content-type: application/json' -d @samples/metrics_report.json
    curl -X PUT  localhost:8000/metrics -H 'content-type: application/json' -d @samples/metrics_report.json   # CACHING_OPEN_INGEST=1
    curl -X POST localhost:8000/upload  -H 'content-type: application/json' -H "Authorization: Bearer $UPLOAD_API_KEY" \
        -d @samples/sample.json
