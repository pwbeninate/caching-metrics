import json
import logging
import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import api, auth, db
from .metrics_models import CacheServerMetricsReport
from .models import ContentCachingInformationResponse

MAX_BODY_BYTES = 1_000_000

app = FastAPI(title="Content Caching Metrics")
log = logging.getLogger("uvicorn.error")
app.include_router(api.router)


@app.exception_handler(RequestValidationError)
async def log_validation_error(request: Request, exc: RequestValidationError):
    """Log why a request was rejected (the access log only shows the 422)."""
    body = (await request.body())[:2000].decode("utf-8", "replace")
    problems = [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']} ({e['type']})" for e in exc.errors()]
    log.warning("422 %s %s content-type=%s\n  errors: %s\n  body[:2000]: %s",
                request.method, request.url.path, request.headers.get("content-type"),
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


# Sign-in: every route below needs a session except those auth.PUBLIC_ROUTES lists.
auth.install(app)


@app.post("/upload", status_code=201)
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


# Apple's declaration docs say the cache sends an HTTP PUT; the OpenAPI spec says POST.
# Accept both on /metrics.
@app.post("/metrics", status_code=202)
def metrics_post(body: CacheServerMetricsReport):
    return _store_metrics(body)


@app.put("/metrics", status_code=202)
def metrics_put(body: CacheServerMetricsReport):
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
