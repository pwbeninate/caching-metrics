"""scripts/import_sqlite.py moves data from the SQLite versions of the service into Postgres."""
import json
import pathlib
import sqlite3
import sys

import pytest

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import import_sqlite  # noqa: E402

METRICS = json.loads((ROOT / "samples/metrics_report.json").read_text())
UPLOAD = json.loads((ROOT / "samples/sample.json").read_text())


@pytest.fixture()
def old_db(tmp_path):
    """An early-schema SQLite file: only a few columns, plus raw_json, as the first versions wrote it."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE metrics_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, received_at TEXT NOT NULL,"
        " report_date TEXT NOT NULL, server_guid TEXT NOT NULL, hostname TEXT NOT NULL,"
        " cache_used INTEGER, raw_json TEXT NOT NULL)"
    )
    for t in ("2026-11-13T20:37:54.164019+00:00", "2026-11-13T20:38:54+00:00"):
        conn.execute(
            "INSERT INTO metrics_reports (received_at, report_date, server_guid, hostname, raw_json)"
            " VALUES (?, 'd', 'g', 'h', ?)", (t, json.dumps(METRICS)))
    conn.execute("CREATE TABLE uploads (id INTEGER PRIMARY KEY AUTOINCREMENT, received_at TEXT NOT NULL,"
                 " status TEXT NOT NULL, raw_json TEXT NOT NULL)")
    conn.execute("INSERT INTO uploads (received_at, status, raw_json) VALUES ('2026-11-14T10:00:00', 'Acknowledged', ?)",
                 (json.dumps(UPLOAD),))
    conn.commit()
    conn.close()
    return str(path)


def test_imports_reports_with_every_column_and_children(db, old_db):
    assert import_sqlite.main([old_db]) == 0
    rows = db.list_metrics()
    assert len(rows) == 2
    got = db.get_metrics(rows[-1]["id"])
    assert got["received_at"] == "2026-11-13T20:37:54.164019+00:00"     # original arrival time kept
    assert got["cpu_load"] == METRICS.get("cpuLoad")                     # columns the old table never had
    assert got["period"] == METRICS["period"]
    assert [p["port"] for p in got["peers"]] == [49461]                  # children rebuilt once
    assert got["payload"] == METRICS


def test_imports_uploads_and_treats_bare_timestamps_as_utc(db, old_db):
    import_sqlite.main([old_db])
    up = db.list_uploads()
    assert len(up) == 1 and up[0]["received_at"] == "2026-11-14T10:00:00+00:00"
    assert up[0]["udid"] == UPLOAD["UDID"]


def test_refuses_to_import_twice_unless_appending(db, old_db, capsys):
    assert import_sqlite.main([old_db]) == 0
    assert import_sqlite.main([old_db]) == 1
    assert "already has 2 reports" in capsys.readouterr().err
    assert len(db.list_metrics()) == 2
    assert import_sqlite.main([old_db, "--append"]) == 0
    assert len(db.list_metrics()) == 4


def test_missing_file_is_an_error_not_an_empty_import(db, tmp_path):
    assert import_sqlite.main([str(tmp_path / "nope.db")]) == 1
    assert not (tmp_path / "nope.db").exists()
