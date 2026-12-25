"""Scheduled jobs. Vercel Schedules (vercel.json) call them with "Authorization: Bearer $CRON_SECRET".

  POST /internal/jobs/retention   daily: clears the payload of reports older than RETENTION_PAYLOAD_DAYS
                                  (default 30) and deletes reports and uploads older than RETENTION_DAYS
                                  (default 180).

The routes are off (404) unless CRON_SECRET is set. They don't use the sign-in session; the secret is the
credential, so auth.is_public() lets them through.
"""
import hmac
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Request

from . import db

log = logging.getLogger("uvicorn.error")
PREFIX = "/internal/jobs"
JOB_PATHS = (f"{PREFIX}/retention",)


def _cron_secret(request: Request) -> None:
    secret = os.environ.get("CRON_SECRET") or ""
    if not secret:
        raise HTTPException(404, "Not found")
    given = request.headers.get("authorization") or ""
    if not hmac.compare_digest(given.encode(), f"Bearer {secret}".encode()):
        log.warning("job refused: %s without the right CRON_SECRET", request.url.path)
        raise HTTPException(401, "Unauthorized")


router = APIRouter(prefix=PREFIX, include_in_schema=False, dependencies=[Depends(_cron_secret)])


def _days(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = 0
    if value < 1:
        log.error("%s must be a whole number of days, at least 1 (got %r)", name, raw)
        raise HTTPException(500, f"{name} is misconfigured. See the server's logs.")
    return value


@router.post("/retention")
def retention():
    payload_days = _days("RETENTION_PAYLOAD_DAYS", 30)
    delete_days = _days("RETENTION_DAYS", 180)
    result = db.apply_retention(payload_days, delete_days)
    log.info("retention: %s (payload after %d days, delete after %d days)", result, payload_days, delete_days)
    return {**result, "payload_days": payload_days, "delete_days": delete_days}
