"""Read-only JSON API behind the dashboard."""
from typing import Literal

from fastapi import APIRouter, HTTPException

from . import db

router = APIRouter(prefix="/api")


@router.get("/caches")
def caches():
    """Latest report for every cache, with a status and fleet totals."""
    return db.fleet_summary()


@router.get("/caches/{guid}")
def cache_detail(guid: str):
    report = db.latest_report_for(guid)
    if report is None:
        raise HTTPException(404, "Unknown cache")
    return report


@router.get("/caches/{guid}/series")
def cache_series(guid: str, range: Literal["1h", "6h", "24h", "7d", "all"] = "24h"):
    data = db.series_for(guid, range)
    if data is None:
        raise HTTPException(404, "Unknown cache")
    return data
