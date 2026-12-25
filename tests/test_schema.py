"""The migrations and the report model must describe the same table.

app.db writes one column per scalar field of CacheServerMetricsReport. The columns themselves are
created by migrations/, so adding a field to the model without a migration fails here, not in
production on the first report that carries it.
"""
import json
import pathlib

import psycopg

from app.metrics_models import CacheServerMetricsReport

METRICS = json.loads((pathlib.Path(__file__).parent.parent / "samples/metrics_report.json").read_text())
PG_TYPES = {"BIGINT": "bigint", "BOOLEAN": "boolean", "DOUBLE PRECISION": "double precision", "TEXT": "text"}


def _columns(url, table):
    with psycopg.connect(url) as conn:
        return {
            name: (dtype, nullable == "YES")
            for name, dtype, nullable in conn.execute(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s",
                (table,),
            )
        }


def test_metrics_columns_match_the_model(db, database_url):
    have = _columns(database_url, "metrics_reports")
    assert have.pop("id") == ("bigint", False)
    assert have.pop("received_at") == ("timestamp with time zone", False)
    assert have.pop("payload") == ("jsonb", True)            # retention clears it on old reports
    assert have.pop("cache_id") == ("bigint", False)          # the registered cache it came from
    want = {
        col: (PG_TYPES[typ], not CacheServerMetricsReport.model_fields[name].is_required())
        for name, col, typ in db.METRIC_FIELDS
    }
    missing = sorted(set(want) - set(have))
    extra = sorted(set(have) - set(want))
    assert not missing, f"add a migration for these model fields: {missing}"
    assert not extra, f"columns with no model field: {extra}"
    assert have == want


def test_child_columns_match_the_insert_lists(db, database_url):
    for key, table in db.CHILD_TABLES.items():
        cols = set(_columns(database_url, table)) - {"id", "report_id"}
        assert cols == set(db.CHILD_FIELDS[key]), table


def test_byte_counters_past_32_bits_round_trip(db):
    big = 5 * 1024 ** 4   # 5 TB: Postgres INTEGER tops out at 2 GiB
    stored = db.insert_metrics(dict(METRICS, cacheUsed=big, bytesFromCacheToClient=big))
    got = db.get_metrics(stored["id"])
    assert got["cache_used"] == big and got["bytes_from_cache_to_client"] == big


def test_deleting_a_report_deletes_its_peers_and_parents(db, database_url):
    rid = db.insert_metrics(METRICS)["id"]
    with psycopg.connect(database_url) as conn:
        conn.execute("DELETE FROM metrics_reports WHERE id = %s", (rid,))
        left = conn.execute(
            "SELECT (SELECT count(*) FROM metrics_peers) + (SELECT count(*) FROM metrics_parents)"
        ).fetchone()[0]
    assert left == 0
