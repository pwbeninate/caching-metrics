"""Read-only JSON API behind the dashboard. Caches are addressed by their registry id."""
from typing import Literal

from fastapi import APIRouter, HTTPException

from . import db

router = APIRouter(prefix="/api")


@router.get("/caches")
def caches():
    """Every active registered cache with its latest report and a status, plus fleet totals."""
    return db.fleet_summary()


@router.get("/caches/{cache_id}")
def cache_detail(cache_id: int):
    report = db.latest_report_for(cache_id)
    if report is None:
        raise HTTPException(404, "Unknown cache, or it hasn't reported yet")
    return report


@router.get("/caches/{cache_id}/series")
def cache_series(cache_id: int, range: Literal["1h", "6h", "24h", "7d", "all"] = "24h"):
    data = db.series_for(cache_id, range)
    if data is None:
        raise HTTPException(404, "Unknown cache, or it hasn't reported yet")
    return data
