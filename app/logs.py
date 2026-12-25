"""Request ids and JSON logs.

Every request gets an id: Vercel's own (the x-vercel-id header) when there is one, else a random one. It's
returned as X-Request-ID and added to each log line written while the request is handled.

On Vercel (or with LOG_FORMAT=json) the app's log lines are JSON, one object per line. INFO goes to stdout
and WARNING and above to stderr, because Vercel's runtime logs take the level from the stream.
"""
import contextvars
import json
import logging
import os
import re
import secrets
import sys
from datetime import datetime, timezone

APP_LOGGER = "uvicorn.error"   # the logger the app's modules use
REQUEST_ID_HEADER = "X-Request-ID"
_VERCEL_ID = re.compile(r"[A-Za-z0-9:_-]{1,128}")

request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")


def new_request_id(headers) -> str:
    given = headers.get("x-vercel-id") or ""
    return given if _VERCEL_ID.fullmatch(given) else secrets.token_hex(8)


async def request_ids(request, call_next):
    """Middleware: set the request id for this request's logs and return it in a response header."""
    setup()
    rid = new_request_id(request.headers)
    token = request_id.set(rid)
    try:
        response = await call_next(request)
    finally:
        request_id.reset(token)
    response.headers[REQUEST_ID_HEADER] = rid
    return response


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = {
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        rid = request_id.get()
        if rid:
            line["request_id"] = rid
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, default=str)


class _Below(logging.Filter):
    def __init__(self, level: int):
        super().__init__()
        self.level = level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < self.level


def wants_json(env=os.environ) -> bool:
    """LOG_FORMAT=json, or on Vercel unless LOG_FORMAT says otherwise."""
    fmt = env.get("LOG_FORMAT", "").strip().lower()
    return fmt == "json" or (not fmt and bool(env.get("VERCEL")))


def setup(env=os.environ) -> None:
    """Send the app's logger to stdout/stderr as JSON lines. Does nothing unless wants_json(), or if it's
    already done. Called at import and again per request, in case the server reconfigures logging when it
    starts (uvicorn does)."""
    if not wants_json(env):
        return
    logger = logging.getLogger(APP_LOGGER)
    if any(isinstance(h.formatter, JsonFormatter) for h in logger.handlers):
        return
    out = logging.StreamHandler(sys.stdout)
    out.addFilter(_Below(logging.WARNING))
    err = logging.StreamHandler(sys.stderr)
    err.setLevel(logging.WARNING)
    for handler in (out, err):
        handler.setFormatter(JsonFormatter())
    logger.handlers[:] = [out, err]
    logger.setLevel(logging.INFO)
    logger.propagate = False
