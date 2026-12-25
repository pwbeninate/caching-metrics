"""Ingest endpoints, the stored-data endpoints and the dashboard.

Caches report to PUT/POST /ingest/<token>, one secret token per registered cache (see app/registry.py).
The older routes are off unless configured:

  CACHING_OPEN_INGEST=1  PUT/POST /metrics accept reports from anyone, for local development. Ignored on
                         Vercel. A report there goes to the registered cache with its serverGUID, which
                         is registered if it isn't yet.
  UPLOAD_API_KEY         turns on POST /upload (MDM responses) for callers that send
                         "Authorization: Bearer <key>".

Scheduled jobs are under /internal/jobs (app/jobs.py). /docs, /redoc and /openapi.json are off in Vercel
production.
"""
import hmac
import json
import logging
import os

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import api, auth, db, jobs, logs, registry, security
from .metrics_models import CacheServerMetricsReport
from .models import ContentCachingInformationResponse

MAX_BODY_BYTES = 1_000_000

logs.setup()
_production = os.environ.get("VERCEL_ENV") == "production"
app = FastAPI(title="Content Caching Metrics", **({"docs_url": None, "redoc_url": None, "openapi_url": None}
                                                    if _production else {}))
log = logging.getLogger(logs.APP_LOGGER)
app.include_router(api.router)
app.include_router(registry.router)
app.include_router(jobs.router)


def _logged_path(path: str) -> str:
    """The request path for logs, with an ingest token blanked out."""
    return "/ingest/<token>" if path.startswith("/ingest/") else path


@app.exception_handler(RequestValidationError)
async def log_validation_error(request: Request, exc: RequestValidationError):
    """Log why a request was rejected (the access log only shows the 422)."""
    body = (await request.body())[:2000].decode("utf-8", "replace")
    problems = [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']} ({e['type']})" for e in exc.errors()]
    log.warning("422 %s %s content-type=%s\n  errors: %s\n  body[:2000]: %s",
                request.method, _logged_path(request.url.path), request.headers.get("content-type"),
                "; ".join(problems), body)
    # Don't echo the input back; the log has the detail.
    detail = [{k: v for k, v in e.items() if k not in ("input", "ctx", "url")} for e in exc.errors()]
    return JSONResponse({"detail": json.loads(json.dumps(detail, default=str))}, status_code=422)


@app.middleware("http")
async def limit_body_size(request: Request, call_next):
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
        return JSONResponse({"detail": "Payload too large"}, status_code=413)
    return await call_next(request)


# Sign-in: every route below needs a session except those auth.is_public() lets through.
auth.install(app)
# Added last, so they run first: every response gets the headers, every log line a request id.
app.middleware("http")(security.security_headers)
app.middleware("http")(logs.request_ids)


# These dependencies run before the body is validated, so a request to a closed route gets its 404
# (or 401) without being parsed and logged as a 422.

def _open_ingest() -> None:
    if os.environ.get("CACHING_OPEN_INGEST", "").lower() not in ("1", "true", "yes") or os.environ.get("VERCEL"):
        raise HTTPException(404, "Not found")


def _upload_key(request: Request) -> None:
    key = os.environ.get("UPLOAD_API_KEY") or ""
    if not key:
        raise HTTPException(404, "Not found")
    scheme, _, given = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), key.encode()):
        raise HTTPException(401, "Bearer key required", headers={"WWW-Authenticate": "Bearer"})


def _token_shape(token: str) -> None:
    if not db.TOKEN_RE.fullmatch(token):
        raise HTTPException(404, "Not found")


# Apple's declaration docs say the cache sends an HTTP PUT; the OpenAPI spec says POST. Accept both.
@app.api_route("/ingest/{token}", methods=["PUT", "POST"], status_code=202, dependencies=[Depends(_token_shape)])
def ingest(token: str, body: CacheServerMetricsReport):
    payload = body.model_dump(mode="json", exclude_none=True)
    try:
        stored = db.ingest(token, payload)
    except db.UnknownToken:
        log.warning("ingest refused: unknown or revoked token")
        raise HTTPException(404, "Not found")
    except db.GuidMismatch as e:
        log.warning("ingest refused for cache %s: report from serverGUID %s, but %s", e.cache_id, e.got, e.reason)
        raise HTTPException(409, "This token belongs to a different cache")
    return JSONResponse(stored, status_code=202)


@app.post("/upload", status_code=201, dependencies=[Depends(_upload_key)])
def upload(body: ContentCachingInformationResponse):
    # mode="json" renders datetimes as ISO 8601 strings so they can be stored as JSON.
    payload = body.model_dump(mode="json", exclude_none=True)
    return db.insert_upload(payload)


@app.get("/uploads")
def uploads(limit: int = 100):
    return db.list_uploads(min(max(limit, 1), 1000))


@app.get("/uploads/{upload_id}")
def upload_detail(upload_id: int):
    row = db.get_upload(upload_id)
    if row is None:
        raise HTTPException(404, "Not found")
    return row


def _store_metrics(body: CacheServerMetricsReport):
    payload = body.model_dump(mode="json", exclude_none=True)
    return JSONResponse(db.insert_metrics(payload), status_code=202)


@app.api_route("/metrics", methods=["PUT", "POST"], status_code=202, dependencies=[Depends(_open_ingest)])
def metrics_open_ingest(body: CacheServerMetricsReport):
    return _store_metrics(body)


@app.get("/metrics")
def metrics_list(limit: int = 100):
    return db.list_metrics(min(max(limit, 1), 1000))


@app.get("/metrics/{report_id}")
def metrics_detail(report_id: int):
    row = db.get_metrics(report_id)
    if row is None:
        raise HTTPException(404, "Not found")
    return row


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/dashboard/")


# Registered last so it can't shadow the API routes.
app.mount("/dashboard", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static"), html=True),
          name="dashboard")
