"""Copy the SQLite database from earlier versions of this service into Postgres.

    DATABASE_URL=postgresql://user:password@host/dbname uv run python scripts/import_sqlite.py data/metrics.db

Each stored report is replayed from its original JSON through the same insert code the service
uses, so columns, peers and parents come out as if the report had just arrived. received_at is
kept. Only id, received_at and raw_json are read, so any schema this service ever wrote works.
Migrations are applied first. Refuses to add to a database that already has reports unless --append.

Each serverGUID in the import becomes a registered cache, named after the first hostname it sent, with no
token. Import before registering those caches yourself: then issue each one a token (Manage caches →
New token). A cache registered first would refuse their reports, as its serverGUID would already be
taken.
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from app import db, migrate  # noqa: E402

BATCH = 500  # reports per transaction


def _table_exists(src: sqlite3.Connection, name: str) -> bool:
    return src.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _received_at(value: str) -> datetime:
    # Earlier versions always wrote UTC ISO 8601 with an offset; treat a bare timestamp as UTC.
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sqlite_path", help="the old database, e.g. data/metrics.db")
    ap.add_argument("--append", action="store_true", help="import even if Postgres already has reports")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.sqlite_path):
        print(f"error: {args.sqlite_path} does not exist", file=sys.stderr)
        return 1
    # Read-only, so a mistyped path can't create an empty file and nothing is changed.
    src = sqlite3.connect(f"file:{args.sqlite_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row

    migrate.upgrade()
    target = db.describe_database()
    with db.transaction() as conn:
        existing = conn.execute("SELECT count(*) AS n FROM metrics_reports").fetchone()["n"]
    if existing and not args.append:
        print(f"error: {target} already has {existing} reports. Pass --append to add these anyway "
              "(reports already copied would then be stored twice).", file=sys.stderr)
        return 1

    reports = uploads = 0
    if _table_exists(src, "metrics_reports"):
        rows = src.execute("SELECT received_at, raw_json FROM metrics_reports ORDER BY id")
        while True:
            batch = rows.fetchmany(BATCH)
            if not batch:
                break
            with db.transaction() as conn:
                for r in batch:
                    db.insert_metrics_with(conn, json.loads(r["raw_json"]), _received_at(r["received_at"]))
            reports += len(batch)
            print(f"  {reports} reports", flush=True)
    if _table_exists(src, "uploads"):
        for r in src.execute("SELECT received_at, raw_json FROM uploads ORDER BY id"):
            db.insert_upload(json.loads(r["raw_json"]), _received_at(r["received_at"]))
            uploads += 1
    src.close()
    print(f"Imported {reports} reports and {uploads} uploads from {args.sqlite_path} into {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
