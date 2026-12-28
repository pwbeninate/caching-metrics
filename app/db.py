"""Postgres storage for the cache registry, metrics reports and MDM uploads.

The schema is owned by migrations/ (Alembic) and is never changed at request time. This module
only reads and writes. Connections come from one pool per process: on Vercel, concurrent requests
on a Fluid Compute instance share it.

Every metrics report belongs to a registered cache (caches). A cache reports through a secret token
(cache_tokens, stored as a SHA-256 hash); see ingest().

Environment:
  DATABASE_URL  postgresql://user:password@host:port/dbname (on Vercel, Neon's pooled URL)
"""
import atexit
import hashlib
import json
import math
import os
import re
import secrets
import threading
import types
import typing
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .metrics_models import CacheServerMetricsReport

# ---- Connections ---------------------------------------------------------------

_pool: Optional[ConnectionPool] = None
_pool_url: Optional[str] = None
_pool_lock = threading.Lock()


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set (postgresql://user:password@host:port/dbname).")
    return url


def describe_database(url: Optional[str] = None) -> str:
    """host:port/dbname, without the password, for log and error messages."""
    info = conninfo_to_dict(url or database_url())
    return f"{info.get('host', 'localhost')}:{info.get('port', 5432)}/{info.get('dbname', '')}"


def _pool_for(url: str) -> ConnectionPool:
    global _pool, _pool_url
    with _pool_lock:
        if _pool is None or _pool_url != url:
            if _pool is not None:
                _pool.close()
            _pool = ConnectionPool(
                url,
                min_size=1,
                max_size=int(os.environ.get("CACHING_DB_POOL_SIZE", "5")),
                max_idle=60,                 # drop idle connections before a serverless instance sleeps
                check=ConnectionPool.check_connection,   # replace connections the server closed
                # Prepared statements off: Neon's pooler (PgBouncer, transaction mode) shares server
                # connections between clients.
                kwargs={"row_factory": dict_row, "prepare_threshold": None},
                open=True,
                name="caching-metrics",
            )
            _pool_url = url
            atexit.register(close_pool)
        return _pool


def close_pool() -> None:
    global _pool, _pool_url
    with _pool_lock:
        if _pool is not None:
            _pool.close()
        _pool, _pool_url = None, None


@contextmanager
def _conn() -> Iterator[psycopg.Connection]:
    """A pooled connection; commits when the block succeeds, rolls back when it raises."""
    with _pool_for(database_url()).connection() as conn:
        yield conn


# ---- Values ---------------------------------------------------------------------


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _as_datetime(value: Union[str, datetime, None]) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value.tzinfo is None:
        raise ValueError("received_at must include a UTC offset")
    return value


def _row(r: Dict[str, Any]) -> Dict[str, Any]:
    """Timestamps go out as UTC ISO 8601 text, as the API has always returned them."""
    return {k: _iso(v) if isinstance(v, datetime) else v for k, v in r.items()}


# ---- MDM uploads ---------------------------------------------------------------


def insert_upload(payload: Dict[str, Any], received_at: Union[str, datetime, None] = None) -> Dict[str, Any]:
    """Store the payload plus summary columns. Returns id and received_at."""
    sr = payload.get("StatusResponse") or {}
    received = _as_datetime(received_at)
    with _conn() as conn:
        row = conn.execute(
            """INSERT INTO uploads (received_at, udid, command_uuid, status, active,
                cache_status, cache_used, cache_free, cache_limit,
                total_bytes_returned_to_clients, payload)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (
                received,
                payload.get("UDID"),
                payload.get("CommandUUID"),
                payload["Status"],
                sr.get("Active"),
                sr.get("CacheStatus"),
                sr.get("CacheUsed"),
                sr.get("CacheFree"),
                sr.get("CacheLimit"),
                sr.get("TotalBytesReturnedToClients"),
                Jsonb(payload),
            ),
        ).fetchone()
    return {"id": row["id"], "received_at": _iso(received)}


def list_uploads(limit: int = 100) -> List[Dict[str, Any]]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, received_at, udid, command_uuid, status, active, cache_status,"
            " cache_used, cache_free, cache_limit, total_bytes_returned_to_clients"
            " FROM uploads ORDER BY id DESC LIMIT %s",
            (limit,),
        ).fetchall()
    return [_row(r) for r in rows]


def get_upload(upload_id: int) -> Optional[Dict[str, Any]]:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM uploads WHERE id = %s", (upload_id,)).fetchone()
    return None if row is None else _row(row)


# ---- Registry -------------------------------------------------------------------
# A token is 32 random bytes as 64 lowercase hex characters. It's shown once, when it's issued; only
# its SHA-256 hash is stored, so the database can't give it back.

TOKEN_RE = re.compile(r"[0-9a-f]{64}")


class UnknownToken(Exception):
    """No such token, or the token or its cache is revoked. Callers answer all three the same way."""


class GuidMismatch(Exception):
    """The report's serverGUID isn't the one this token's cache is bound to (or another cache has it)."""

    def __init__(self, cache_id: int, got: str, reason: str):
        super().__init__(reason)
        self.cache_id, self.got, self.reason = cache_id, got, reason


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _cache_for_guid(conn: psycopg.Connection, guid: str, hostname: Optional[str]) -> int:
    """The registered cache with this serverGUID; registers one named after the host if there's none."""
    row = conn.execute("SELECT id FROM caches WHERE server_guid = %s", (guid,)).fetchone()
    if row is None:
        row = conn.execute(
            "INSERT INTO caches (name, server_guid) VALUES (%s, %s) ON CONFLICT (server_guid) DO NOTHING RETURNING id",
            (hostname or guid, guid)).fetchone()
    if row is None:   # registered by a concurrent insert
        row = conn.execute("SELECT id FROM caches WHERE server_guid = %s", (guid,)).fetchone()
    return row["id"]


def ingest(token: str, payload: Dict[str, Any], received_at: Union[str, datetime, None] = None) -> Dict[str, Any]:
    """Store a report sent to /ingest/<token>.

    The first report through a cache's tokens binds the cache to the report's serverGUID; after that,
    a report from another serverGUID is refused. Raises UnknownToken or GuidMismatch, storing nothing."""
    if not TOKEN_RE.fullmatch(token):
        raise UnknownToken()
    received = _as_datetime(received_at)
    guid = payload["serverGUID"]
    with _conn() as conn:
        row = conn.execute(
            "SELECT t.id AS token_id, c.id AS cache_id, c.server_guid FROM cache_tokens t "
            "JOIN caches c ON c.id = t.cache_id "
            "WHERE t.token_hash = %s AND t.revoked_at IS NULL AND c.status = 'active' FOR UPDATE OF c",
            (token_hash(token),)).fetchone()
        if row is None:
            raise UnknownToken()
        cache_id = row["cache_id"]
        if row["server_guid"] is None:
            other = conn.execute("SELECT id FROM caches WHERE server_guid = %s", (guid,)).fetchone()
            if other is not None:
                raise GuidMismatch(cache_id, guid, f"that serverGUID already belongs to cache {other['id']}")
            conn.execute("UPDATE caches SET server_guid = %s WHERE id = %s", (guid, cache_id))
        elif row["server_guid"] != guid:
            raise GuidMismatch(cache_id, guid, f"the cache is bound to serverGUID {row['server_guid']}")
        stored = insert_metrics_with(conn, payload, received, cache_id=cache_id)
        conn.execute("UPDATE cache_tokens SET last_used_at = GREATEST(last_used_at, %s) WHERE id = %s",
                     (received, row["token_id"]))
    return stored


_CACHE_COLS = "id, name, notes, server_guid, status, declaration_id, created_at, last_seen_at"
_TOKEN_COLS = "id, cache_id, created_at, last_used_at, revoked_at"


def _registered(cache: Dict[str, Any], tokens: List[Dict[str, Any]]) -> Dict[str, Any]:
    d = _row(cache)
    d["declaration_id"] = str(cache["declaration_id"]).upper()
    d["tokens"] = [_row({k: v for k, v in t.items() if k != "cache_id"}) for t in tokens]
    return d


def _get_registered(conn: psycopg.Connection, cache_id: int) -> Optional[Dict[str, Any]]:
    cache = conn.execute(f"SELECT {_CACHE_COLS} FROM caches WHERE id = %s", (cache_id,)).fetchone()
    if cache is None:
        return None
    tokens = conn.execute(f"SELECT {_TOKEN_COLS} FROM cache_tokens WHERE cache_id = %s ORDER BY id",
                          (cache_id,)).fetchall()
    return _registered(cache, tokens)


def list_registry() -> List[Dict[str, Any]]:
    """Every registered cache with its tokens (never their hashes): active first, then by name."""
    with _conn() as conn:
        caches = conn.execute(f"SELECT {_CACHE_COLS} FROM caches ORDER BY status, lower(name), id").fetchall()
        tokens = conn.execute(f"SELECT {_TOKEN_COLS} FROM cache_tokens ORDER BY id").fetchall()
    by_cache: Dict[int, List[Dict[str, Any]]] = {}
    for t in tokens:
        by_cache.setdefault(t["cache_id"], []).append(t)
    return [_registered(c, by_cache.get(c["id"], [])) for c in caches]


def get_registered(cache_id: int) -> Optional[Dict[str, Any]]:
    with _conn() as conn:
        return _get_registered(conn, cache_id)


def _new_token(conn: psycopg.Connection, cache_id: int) -> Tuple[Dict[str, Any], str]:
    token = secrets.token_hex(32)
    row = conn.execute(
        f"INSERT INTO cache_tokens (cache_id, token_hash) VALUES (%s, %s) RETURNING {_TOKEN_COLS}",
        (cache_id, token_hash(token))).fetchone()
    return _row({k: v for k, v in row.items() if k != "cache_id"}), token


def create_cache(name: str, notes: str = "") -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """Register a cache and issue its first token. Returns the cache, the token's record and the token."""
    with _conn() as conn:
        cache_id = conn.execute("INSERT INTO caches (name, notes) VALUES (%s, %s) RETURNING id",
                                (name, notes)).fetchone()["id"]
        token_row, token = _new_token(conn, cache_id)
        return _get_registered(conn, cache_id), token_row, token


def issue_token(cache_id: int) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], str]]:
    """A new token for an active cache (to rotate: issue, redeploy the declaration, revoke the old one).
    None if there's no such active cache."""
    with _conn() as conn:
        found = conn.execute("SELECT id FROM caches WHERE id = %s AND status = 'active' FOR UPDATE",
                             (cache_id,)).fetchone()
        if found is None:
            return None
        token_row, token = _new_token(conn, cache_id)
        return _get_registered(conn, cache_id), token_row, token


def update_cache(cache_id: int, name: Optional[str] = None, notes: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with _conn() as conn:
        found = conn.execute(
            "UPDATE caches SET name = COALESCE(%s, name), notes = COALESCE(%s, notes) WHERE id = %s RETURNING id",
            (name, notes, cache_id)).fetchone()
        return None if found is None else _get_registered(conn, cache_id)


def revoke_cache(cache_id: int) -> Optional[Dict[str, Any]]:
    """Stop accepting reports from the cache (through any of its tokens). Its reports are kept."""
    with _conn() as conn:
        found = conn.execute("UPDATE caches SET status = 'revoked' WHERE id = %s RETURNING id",
                             (cache_id,)).fetchone()
        return None if found is None else _get_registered(conn, cache_id)


def revoke_token(cache_id: int, token_id: int) -> Optional[Dict[str, Any]]:
    with _conn() as conn:
        found = conn.execute(
            "UPDATE cache_tokens SET revoked_at = COALESCE(revoked_at, now()) WHERE id = %s AND cache_id = %s "
            "RETURNING id", (token_id, cache_id)).fetchone()
        return None if found is None else _get_registered(conn, cache_id)


# ---- Metrics reports -------------------------------------------------------
# One column per scalar field of CacheServerMetricsReport, named and typed from the model.
# The migrations create the columns; tests/test_schema.py fails if the two ever disagree.
# parents/peers go in child tables (one row per cache).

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
        return "BIGINT" if isinstance(typing.get_args(t)[0], int) else "TEXT"
    if t is bool:
        return "BOOLEAN"
    if t is int:
        return "BIGINT"   # byte counters pass 2^31 quickly; Postgres INTEGER is 32-bit
    if t is float:
        return "DOUBLE PRECISION"
    return "TEXT"         # strings, and dates kept as the ISO 8601 text the cache sent


# (json name, column name, sql type) for every non-array field in the report.
METRIC_FIELDS = [
    (name, snake(name), _sql_type(f.annotation))
    for name, f in CacheServerMetricsReport.model_fields.items()
    if name not in CHILD_TABLES
]


def _value(v: Any) -> Any:
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return v


def _insert_children(conn: psycopg.Connection, report_id: int, payload: Dict[str, Any]) -> None:
    for key, table in CHILD_TABLES.items():
        items = payload.get(key) or []
        if not items:
            continue
        fields = CHILD_FIELDS[key]
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO {table} (report_id, {', '.join(fields)}) "
                f"VALUES (%s, {', '.join(['%s'] * len(fields))})",
                [[report_id] + [_value(item.get(f)) for f in fields] for item in items],
            )


def insert_metrics_with(conn: psycopg.Connection, payload: Dict[str, Any],
                        received_at: Union[str, datetime, None] = None,
                        cache_id: Optional[int] = None) -> Dict[str, Any]:
    """insert_metrics on a connection you hold, so a bulk load can share one transaction.

    Without cache_id, the report goes to the registered cache with its serverGUID, which is registered
    (with no token) if there isn't one: that's for the importer, the demo seeder and open ingest."""
    received = _as_datetime(received_at)
    if cache_id is None:
        cache_id = _cache_for_guid(conn, payload["serverGUID"], payload.get("hostname"))
    cols = ", ".join(c for _, c, _ in METRIC_FIELDS)
    marks = ", ".join(["%s"] * len(METRIC_FIELDS))
    row = conn.execute(
        f"INSERT INTO metrics_reports (received_at, cache_id, {cols}, payload) "
        f"VALUES (%s, %s, {marks}, %s) RETURNING id",
        [received, cache_id] + [_value(payload.get(n)) for n, _, _ in METRIC_FIELDS] + [Jsonb(payload)],
    ).fetchone()
    _insert_children(conn, row["id"], payload)
    conn.execute("UPDATE caches SET last_seen_at = GREATEST(last_seen_at, %s) WHERE id = %s", (received, cache_id))
    return {"id": row["id"], "received_at": _iso(received)}


def insert_metrics(payload: Dict[str, Any], received_at: Union[str, datetime, None] = None) -> Dict[str, Any]:
    """Store a report. received_at defaults to now; the demo seeder and importer backdate it."""
    with _conn() as conn:
        return insert_metrics_with(conn, payload, received_at)


@contextmanager
def transaction() -> Iterator[psycopg.Connection]:
    """One pooled connection and transaction for several writes (bulk loads)."""
    with _conn() as conn:
        yield conn


def list_metrics(limit: int = 100) -> List[Dict[str, Any]]:
    """Newest first; every scalar column, without the payload or child rows."""
    cols = ", ".join(["id", "received_at"] + [c for _, c, _ in METRIC_FIELDS])
    with _conn() as conn:
        rows = conn.execute(
            f"SELECT {cols} FROM metrics_reports ORDER BY id DESC LIMIT %s", (limit,)
        ).fetchall()
    return [_row(r) for r in rows]


def get_metrics(report_id: int) -> Optional[Dict[str, Any]]:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM metrics_reports WHERE id = %s", (report_id,)).fetchone()
        if row is None:
            return None
        d = _row(row)
        for key, table in CHILD_TABLES.items():
            d[key] = conn.execute(
                f"SELECT {', '.join(CHILD_FIELDS[key])} FROM {table} WHERE report_id = %s ORDER BY id",
                (report_id,),
            ).fetchall()
    return d


# ---- Dashboard queries -------------------------------------------------------
# Time is bucketed on received_at (server clock). report_date carries each cache's own UTC
# offset, so it can't be compared across caches.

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


def _age_seconds(received_at: Union[str, datetime], now: datetime) -> float:
    return (now - _as_datetime(received_at)).total_seconds()


def _status(row: Dict[str, Any], age: float) -> str:
    threshold = max(row.get("period") or 0, MAX_REPORT_INTERVAL)
    if age > threshold:
        return "stale"
    if not row.get("active"):
        return "inactive"
    return "ok"


def fleet_summary(spark_points: int = 30) -> Dict[str, Any]:
    """Every active registered cache with its latest report (if any) and a status, and fleet-wide totals.
    A cache that hasn't reported yet has status "never" and no report fields."""
    now = _now()
    cols = "id AS report_id, received_at, hostname, hardware, build_version, active, activated, " \
           "registration_state, cache_used, cache_free, cache_limit, connected_clients, period, report_date"
    with _conn() as conn:
        rows = [_row(r) for r in conn.execute(
            f"SELECT c.id, c.name, c.server_guid, r.* FROM caches c LEFT JOIN LATERAL "
            f"(SELECT {cols} FROM metrics_reports m WHERE m.cache_id = c.id ORDER BY id DESC LIMIT 1) r ON true "
            "WHERE c.status = 'active' ORDER BY lower(c.name), c.id")]
        spark: Dict[int, List[Any]] = {}
        for r in conn.execute(
            "SELECT c.id, s.cache_used FROM caches c CROSS JOIN LATERAL "
            "(SELECT id, cache_used FROM metrics_reports m WHERE m.cache_id = c.id ORDER BY id DESC LIMIT %s) s "
            "WHERE c.status = 'active' ORDER BY c.id, s.id",
            (spark_points,),
        ):
            spark.setdefault(r["id"], []).append(r["cache_used"])
        served = conn.execute(
            "SELECT " + ", ".join(f"SUM(m.{c})::bigint AS {c}" for c in SERVED_FIELDS) +
            " FROM metrics_reports m JOIN caches c ON c.id = m.cache_id AND c.status = 'active'"
            " WHERE m.received_at >= %s", (now - timedelta(hours=24),)).fetchone()
    cache_b, origin_b, parent_b, peer_b = (served[c] for c in SERVED_FIELDS)
    parts = [v for v in (cache_b, origin_b, parent_b, peer_b) if v is not None]
    # Parent and peer caches are one "other" source on the overview; None means no data at all.
    peers_parents = None if parent_b is None and peer_b is None else (parent_b or 0) + (peer_b or 0)
    for r in rows:
        r["spark"] = spark.get(r["id"], [])
        if r["report_id"] is None:
            r["age_seconds"], r["status"] = None, "never"
            continue
        age = _age_seconds(r["received_at"], now)
        r["age_seconds"] = round(age)
        r["status"] = _status(r, age)
    return {
        "caches": rows,
        "totals": {
            "caches": len(rows),
            "stale": sum(r["status"] == "stale" for r in rows),
            "inactive": sum(r["status"] == "inactive" for r in rows),
            "never": sum(r["status"] == "never" for r in rows),
            "cache_used": sum(r["cache_used"] or 0 for r in rows),
            "cache_free": sum(r["cache_free"] or 0 for r in rows),
            "connected_clients": sum(r["connected_clients"] or 0 for r in rows),
            "bytes_served_24h": sum(parts) if parts else None,
            "served_24h": {"cache": cache_b, "origin": origin_b, "peers_parents": peers_parents},
        },
        "generated_at": _iso(now),
    }


_DETAIL_RE = re.compile(r"^\s*(\S.*?)\s*:\s*(\d+)\s*$")


def parse_cache_details(text: Optional[str]) -> Optional[List[Dict[str, Any]]]:
    """The cache's contents by type, from cacheDetails ("Movies : 2186530223, iCloud : 1229286956, ...").

    Largest first, with "Other" last; zero-byte types dropped, a repeated type summed. None when
    there's nothing to show: no field, an empty one, or "unavailable"."""
    totals: Dict[str, int] = {}
    for piece in (text or "").split(","):
        m = _DETAIL_RE.match(piece)
        if m and int(m.group(2)) > 0:
            totals[m.group(1)] = totals.get(m.group(1), 0) + int(m.group(2))
    if not totals:
        return None
    ranked = sorted(totals.items(), key=lambda kv: (kv[0] == "Other", -kv[1]))
    return [{"type": k, "bytes": v} for k, v in ranked]


def latest_report_for(cache_id: int) -> Optional[Dict[str, Any]]:
    """The cache's latest full report, plus its registry name and status, and its contents by type
    (content_types, see parse_cache_details). None if it hasn't reported."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT m.id, c.name, c.status FROM caches c JOIN metrics_reports m ON m.cache_id = c.id "
            "WHERE c.id = %s ORDER BY m.id DESC LIMIT 1", (cache_id,)
        ).fetchone()
    if row is None:
        return None
    report = get_metrics(row["id"])
    report["age_seconds"] = round(_age_seconds(report["received_at"], _now()))
    report["status"] = _status(report, report["age_seconds"])
    report["cache"] = {"id": cache_id, "name": row["name"], "status": row["status"]}
    report["content_types"] = parse_cache_details(report.get("cache_details"))
    return report


def _bucket_for(first_seen: Optional[datetime], now: datetime) -> int:
    """Pick a bucket for the 'all' range so a chart has about MAX_POINTS points."""
    if first_seen is None:
        return 60
    span = max((now - first_seen).total_seconds(), 1)
    return max(60, int(math.ceil(span / MAX_POINTS / 60.0)) * 60)


def series_for(cache_id: int, range_key: str) -> Optional[Dict[str, Any]]:
    """Time series for one cache. None if the cache has never reported."""
    if range_key not in RANGES:
        raise ValueError(f"range must be one of {', '.join(RANGES)}")
    window, bucket = RANGES[range_key]
    now = _now()
    with _conn() as conn:
        first = conn.execute(
            "SELECT MIN(received_at) AS m FROM metrics_reports WHERE cache_id = %s", (cache_id,)
        ).fetchone()["m"]
        if first is None:
            return None
        if bucket is None:
            bucket = _bucket_for(first, now)
        aggs = [f"AVG({c})::double precision AS {c}" for c in GAUGE_FIELDS] + \
               [f"SUM({c})::bigint AS {c}" for c in COUNTER_FIELDS]
        params: List[Any] = [bucket, bucket, cache_id]
        since = ""
        if window:
            since = " AND received_at >= %s"
            params.append(now - timedelta(seconds=window))
        # bucket, the window start and cache_id are bound parameters; column names come from the
        # constant lists above, never from the request.
        rows = conn.execute(
            f"SELECT (floor(extract(epoch FROM received_at) / %s) * %s)::bigint AS t, {', '.join(aggs)} "
            f"FROM metrics_reports WHERE cache_id = %s{since} GROUP BY t ORDER BY t",
            params,
        ).fetchall()
    fields = GAUGE_FIELDS + COUNTER_FIELDS
    series = {f: [r[f] for r in rows] for f in fields}
    return {
        "cache_id": cache_id,
        "range": range_key,
        "bucket_seconds": bucket,
        "t": [r["t"] for r in rows],
        "series": series,
        # lets the UI tell "no traffic recorded" (all null) from a real zero
        "available": {f: any(v is not None for v in series[f]) for f in fields},
    }


# ---- Retention -------------------------------------------------------------------


def apply_retention(payload_days: int, delete_days: int) -> Dict[str, int]:
    """Clear the original JSON of reports older than payload_days and delete reports and MDM uploads
    older than delete_days (a report's peers and parents go with it). Running it twice is harmless."""
    now = _now()
    payload_cutoff, delete_cutoff = now - timedelta(days=payload_days), now - timedelta(days=delete_days)
    with _conn() as conn:
        deleted = conn.execute("DELETE FROM metrics_reports WHERE received_at < %s", (delete_cutoff,)).rowcount
        cleared = conn.execute("UPDATE metrics_reports SET payload = NULL WHERE received_at < %s "
                               "AND payload IS NOT NULL", (payload_cutoff,)).rowcount
        uploads = conn.execute("DELETE FROM uploads WHERE received_at < %s", (delete_cutoff,)).rowcount
    return {"reports_deleted": deleted, "payloads_cleared": cleared, "uploads_deleted": uploads}
