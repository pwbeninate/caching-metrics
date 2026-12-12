import json
import os
import re
import sqlite3
import types
import typing
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .metrics_models import CacheServerMetricsReport

COLUMNS = """
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at TEXT NOT NULL,
    udid TEXT,
    command_uuid TEXT,
    status TEXT NOT NULL,
    active INTEGER,
    cache_status TEXT,
    cache_used INTEGER,
    cache_free INTEGER,
    cache_limit INTEGER,
    total_bytes_returned_to_clients INTEGER,
    raw_json TEXT NOT NULL
"""


def db_path() -> str:
    return os.environ.get("CACHING_DB", "./data/metrics.db")


def connect() -> sqlite3.Connection:
    path = db_path()
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(f"CREATE TABLE IF NOT EXISTS uploads ({COLUMNS})")
    return conn


def insert_upload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Store the raw payload plus summary columns. Returns id and received_at."""
    sr = payload.get("StatusResponse") or {}
    received_at = datetime.now(timezone.utc).isoformat()
    active = sr.get("Active")
    with connect() as conn:
        cur = conn.execute(
            """INSERT INTO uploads (received_at, udid, command_uuid, status, active,
                cache_status, cache_used, cache_free, cache_limit,
                total_bytes_returned_to_clients, raw_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                received_at,
                payload.get("UDID"),
                payload.get("CommandUUID"),
                payload["Status"],
                None if active is None else int(active),
                sr.get("CacheStatus"),
                sr.get("CacheUsed"),
                sr.get("CacheFree"),
                sr.get("CacheLimit"),
                sr.get("TotalBytesReturnedToClients"),
                json.dumps(payload),
            ),
        )
        return {"id": cur.lastrowid, "received_at": received_at}


def list_uploads(limit: int = 100) -> List[Dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, received_at, udid, command_uuid, status, active, cache_status,"
            " cache_used, cache_free, cache_limit, total_bytes_returned_to_clients"
            " FROM uploads ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_upload(upload_id: int) -> Optional[Dict[str, Any]]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM uploads WHERE id = ?", (upload_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["payload"] = json.loads(d.pop("raw_json"))
    return d


# ---- Metrics reports -------------------------------------------------------
# One column per scalar field of CacheServerMetricsReport, generated from the model so
# the table can't drift from it. parents/peers go in child tables (one row per cache).

CHILD_TABLES = {"parents": "metrics_parents", "peers": "metrics_peers"}
CHILD_FIELDS = {
    "parents": ["address", "port", "guid", "healthy", "version", "details"],
    "peers": ["address", "port", "guid", "healthy", "friendly", "version", "details"],
}


def snake(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def _sql_type(annotation: Any) -> str:
    t = annotation
    # types.UnionType (X | Y syntax) only exists on Python 3.10+
    union_types = (typing.Union, getattr(types, "UnionType", typing.Union))
    if typing.get_origin(t) in union_types:
        t = next(a for a in typing.get_args(t) if a is not type(None))
    if typing.get_origin(t) is typing.Literal:
        return "INTEGER" if isinstance(typing.get_args(t)[0], int) else "TEXT"
    if t in (int, bool):
        return "INTEGER"
    if t is float:
        return "REAL"
    return "TEXT"


# (json name, column name, sql type) for every non-array field in the report.
METRIC_FIELDS = [
    (name, snake(name), _sql_type(f.annotation))
    for name, f in CacheServerMetricsReport.model_fields.items()
    if name not in CHILD_TABLES
]


def _value(v: Any) -> Any:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return v


def _child_value(v: Any) -> Any:
    # peers[].details is an object on real caches; keep it as JSON text.
    return _value(v)


def _connect_metrics() -> sqlite3.Connection:
    conn = connect()
    cols = ",\n    ".join(f"{col} {typ}" for _, col, typ in METRIC_FIELDS)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS metrics_reports (\n"
        "    id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
        "    received_at TEXT NOT NULL,\n"
        f"    {cols},\n"
        "    raw_json TEXT NOT NULL\n)"
    )
    for key, table in CHILD_TABLES.items():
        extra = ", ".join(
            f"{f} {'INTEGER' if f in ('port', 'healthy', 'friendly') else 'TEXT'}"
            for f in CHILD_FIELDS[key]
        )
        conn.execute(
            f"CREATE TABLE IF NOT EXISTS {table} "
            f"(id INTEGER PRIMARY KEY AUTOINCREMENT, report_id INTEGER NOT NULL, {extra})"
        )
        conn.execute(f"CREATE INDEX IF NOT EXISTS {table}_report ON {table}(report_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS metrics_guid_date ON metrics_reports(server_guid, report_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS metrics_guid_received ON metrics_reports(server_guid, received_at)")

    # Migrate older databases that only had the first few columns.
    have = {r["name"] for r in conn.execute("PRAGMA table_info(metrics_reports)")}
    added = [(n, c, t) for n, c, t in METRIC_FIELDS if c not in have]
    if added:
        for _, col, typ in added:
            conn.execute(f"ALTER TABLE metrics_reports ADD COLUMN {col} {typ}")
        for row in conn.execute("SELECT id, raw_json FROM metrics_reports").fetchall():
            payload = json.loads(row["raw_json"])
            sets = ", ".join(f"{c} = ?" for _, c, _ in added)
            conn.execute(
                f"UPDATE metrics_reports SET {sets} WHERE id = ?",
                [_value(payload.get(n)) for n, _, _ in added] + [row["id"]],
            )
            _insert_children(conn, row["id"], payload, only_if_missing=True)
    conn.commit()
    return conn


def _insert_children(conn: sqlite3.Connection, report_id: int, payload: Dict[str, Any],
                     only_if_missing: bool = False) -> None:
    for key, table in CHILD_TABLES.items():
        if only_if_missing and conn.execute(
            f"SELECT 1 FROM {table} WHERE report_id = ?", (report_id,)
        ).fetchone():
            continue
        fields = CHILD_FIELDS[key]
        for item in payload.get(key) or []:
            conn.execute(
                f"INSERT INTO {table} (report_id, {', '.join(fields)}) "
                f"VALUES (?, {', '.join('?' * len(fields))})",
                [report_id] + [_child_value(item.get(f)) for f in fields],
            )


def insert_metrics(payload: Dict[str, Any], received_at: Optional[str] = None) -> Dict[str, Any]:
    """Store a report. received_at (ISO, UTC) defaults to now; the demo seeder backdates it."""
    received_at = received_at or datetime.now(timezone.utc).isoformat()
    cols = ", ".join(c for _, c, _ in METRIC_FIELDS)
    marks = ", ".join("?" * len(METRIC_FIELDS))
    with _connect_metrics() as conn:
        cur = conn.execute(
            f"INSERT INTO metrics_reports (received_at, {cols}, raw_json) VALUES (?, {marks}, ?)",
            [received_at] + [_value(payload.get(n)) for n, _, _ in METRIC_FIELDS] + [json.dumps(payload)],
        )
        _insert_children(conn, cur.lastrowid, payload)
        return {"id": cur.lastrowid, "received_at": received_at}


def list_metrics(limit: int = 100) -> List[Dict[str, Any]]:
    """Newest first; every scalar column, without raw_json or child rows."""
    cols = ", ".join(["id", "received_at"] + [c for _, c, _ in METRIC_FIELDS])
    with _connect_metrics() as conn:
        rows = conn.execute(
            f"SELECT {cols} FROM metrics_reports ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_metrics(report_id: int) -> Optional[Dict[str, Any]]:
    with _connect_metrics() as conn:
        row = conn.execute("SELECT * FROM metrics_reports WHERE id = ?", (report_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["payload"] = json.loads(d.pop("raw_json"))
        for key, table in CHILD_TABLES.items():
            d[key] = [
                dict(r)
                for r in conn.execute(
                    f"SELECT {', '.join(CHILD_FIELDS[key])} FROM {table} WHERE report_id = ? ORDER BY id",
                    (report_id,),
                )
            ]
    return d


# ---- Dashboard queries -------------------------------------------------------
# Time is bucketed on received_at (server clock, UTC ISO text). report_date carries each
# cache's own UTC offset, so it can't be compared across caches.

import math  # noqa: E402
from datetime import timedelta  # noqa: E402

# Gauges are averaged per bucket; counters are per-report deltas, so they are summed.
GAUGE_FIELDS = ["cache_used", "cache_free", "connected_clients", "peak_clients", "cpu_load"]
COUNTER_FIELDS = [
    "bytes_from_cache_to_client",
    "bytes_from_origin_to_client",
    "bytes_from_parent_to_client",
    "bytes_from_peer_to_client",
    "requests_from_client",
    "requests_from_peer",
    "requests_from_child",
]
SERVED_FIELDS = COUNTER_FIELDS[:4]  # bytes delivered to clients, by source

# range -> (window seconds or None for all, bucket seconds or None to derive)
RANGES = {"1h": (3600, 60), "6h": (21600, 120), "24h": (86400, 300), "7d": (604800, 1800), "all": (None, None)}
MAX_POINTS = 300
MAX_REPORT_INTERVAL = 86400  # longest interval a cache may take between reports


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _age_seconds(received_at: str, now: datetime) -> float:
    return (now - datetime.fromisoformat(received_at)).total_seconds()


def _status(row: Dict[str, Any], age: float) -> str:
    threshold = max(row.get("period") or 0, MAX_REPORT_INTERVAL)
    if age > threshold:
        return "stale"
    if not row.get("active"):
        return "inactive"
    return "ok"


def fleet_summary(spark_points: int = 30) -> Dict[str, Any]:
    """Latest report per cache, a status for each, and fleet-wide totals."""
    now = _now()
    cols = "id, received_at, server_guid, hostname, hardware, build_version, active, activated, " \
           "registration_state, cache_used, cache_free, cache_limit, connected_clients, period, report_date"
    with _connect_metrics() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT {cols} FROM metrics_reports WHERE id IN "
            "(SELECT MAX(id) FROM metrics_reports GROUP BY server_guid) ORDER BY hostname")]
        for r in rows:
            r["spark"] = [x[0] for x in reversed(conn.execute(
                "SELECT cache_used FROM metrics_reports WHERE server_guid = ? ORDER BY id DESC LIMIT ?",
                (r["server_guid"], spark_points)).fetchall())]
        since = _iso(now - timedelta(hours=24))
        served = conn.execute(
            "SELECT " + ", ".join(f"SUM({c})" for c in SERVED_FIELDS) +
            " FROM metrics_reports WHERE received_at >= ?", (since,)).fetchone()
    parts = [v for v in served if v is not None]
    cache_b, origin_b, parent_b, peer_b = served   # order of SERVED_FIELDS
    # Parent and peer caches are one "other" source on the overview; None means no data at all.
    peers_parents = None if parent_b is None and peer_b is None else (parent_b or 0) + (peer_b or 0)
    for r in rows:
        age = _age_seconds(r["received_at"], now)
        r["age_seconds"] = round(age)
        r["status"] = _status(r, age)
    return {
        "caches": rows,
        "totals": {
            "caches": len(rows),
            "stale": sum(r["status"] == "stale" for r in rows),
            "inactive": sum(r["status"] == "inactive" for r in rows),
            "cache_used": sum(r["cache_used"] or 0 for r in rows),
            "cache_free": sum(r["cache_free"] or 0 for r in rows),
            "connected_clients": sum(r["connected_clients"] or 0 for r in rows),
            "bytes_served_24h": sum(parts) if parts else None,
            "served_24h": {"cache": cache_b, "origin": origin_b, "peers_parents": peers_parents},
        },
        "generated_at": _iso(now),
    }


def latest_report_for(guid: str) -> Optional[Dict[str, Any]]:
    with _connect_metrics() as conn:
        row = conn.execute(
            "SELECT id FROM metrics_reports WHERE server_guid = ? ORDER BY id DESC LIMIT 1", (guid,)
        ).fetchone()
    if row is None:
        return None
    report = get_metrics(row["id"])
    report["age_seconds"] = round(_age_seconds(report["received_at"], _now()))
    report["status"] = _status(report, report["age_seconds"])
    return report


def _bucket_for(first_seen: Optional[str], now: datetime) -> int:
    """Pick a bucket for the 'all' range so a chart has about MAX_POINTS points."""
    if first_seen is None:
        return 60
    span = max((now - datetime.fromisoformat(first_seen)).total_seconds(), 1)
    return max(60, int(math.ceil(span / MAX_POINTS / 60.0)) * 60)


def series_for(guid: str, range_key: str) -> Optional[Dict[str, Any]]:
    """Time series for one cache. None if the cache has never reported."""
    if range_key not in RANGES:
        raise ValueError(f"range must be one of {', '.join(RANGES)}")
    window, bucket = RANGES[range_key]
    now = _now()
    with _connect_metrics() as conn:
        first = conn.execute(
            "SELECT MIN(received_at) AS m FROM metrics_reports WHERE server_guid = ?", (guid,)
        ).fetchone()["m"]
        if first is None:
            return None
        if bucket is None:
            bucket = _bucket_for(first, now)
        since = _iso(now - timedelta(seconds=window)) if window else ""
        aggs = [f"AVG({c}) AS {c}" for c in GAUGE_FIELDS] + [f"SUM({c}) AS {c}" for c in COUNTER_FIELDS]
        # bucket, window start and guid are bound or validated ints/strings; column names
        # come from the constant lists above, never from the request.
        rows = conn.execute(
            f"SELECT (CAST(strftime('%s', received_at) AS INTEGER) / ?) * ? AS t, {', '.join(aggs)} "
            "FROM metrics_reports WHERE server_guid = ? AND received_at >= ? GROUP BY t ORDER BY t",
            (bucket, bucket, guid, since),
        ).fetchall()
    fields = GAUGE_FIELDS + COUNTER_FIELDS
    series = {f: [r[f] for r in rows] for f in fields}
    return {
        "guid": guid,
        "range": range_key,
        "bucket_seconds": bucket,
        "t": [r["t"] for r in rows],
        "series": series,
        # lets the UI tell "no traffic recorded" (all null) from a real zero
        "available": {f: any(v is not None for v in series[f]) for f in fields},
    }
