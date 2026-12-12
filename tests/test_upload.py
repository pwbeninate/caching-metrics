import json
import pathlib

import pytest
from fastapi.testclient import TestClient

SAMPLE = json.loads((pathlib.Path(__file__).parent.parent / "samples/sample.json").read_text())


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CACHING_DB", str(tmp_path / "t.db"))
    from app.main import app

    return TestClient(app)


def test_valid_upload_roundtrip(client):
    r = client.post("/upload", json=SAMPLE)
    assert r.status_code == 201
    uid = r.json()["id"]
    got = client.get(f"/uploads/{uid}").json()
    assert got["udid"] == SAMPLE["UDID"]
    assert got["cache_used"] == 1048576
    assert got["payload"]["StatusResponse"]["CacheDetails"]["iCloud"] == 2048
    assert client.get("/uploads").json()[0]["id"] == uid


def test_missing_status(client):
    bad = {k: v for k, v in SAMPLE.items() if k != "Status"}
    assert client.post("/upload", json=bad).status_code == 422


def test_bad_enum(client):
    bad = json.loads(json.dumps(SAMPLE))
    bad["StatusResponse"]["CacheStatus"] = "BAD"
    assert client.post("/upload", json=bad).status_code == 422


def test_wrong_type(client):
    bad = json.loads(json.dumps(SAMPLE))
    bad["StatusResponse"]["CacheUsed"] = "x"
    assert client.post("/upload", json=bad).status_code == 422


def test_unknown_key_accepted(client):
    ok = json.loads(json.dumps(SAMPLE))
    ok["StatusResponse"]["FutureField"] = 1
    assert client.post("/upload", json=ok).status_code == 201


def test_not_found(client):
    assert client.get("/uploads/999").status_code == 404


METRICS = json.loads((pathlib.Path(__file__).parent.parent / "samples/metrics_report.json").read_text())


@pytest.mark.parametrize("method", ["post", "put"])
def test_metrics_accepts_post_and_put(client, method):
    r = getattr(client, method)("/metrics", json=METRICS)
    assert r.status_code == 202
    got = client.get(f"/metrics/{r.json()['id']}").json()
    assert got["server_guid"] == METRICS["serverGUID"]
    assert got["payload"]["bytesFromCacheToClient"] == 5242880
    assert client.get("/metrics").json()[0]["hostname"] == "cache01.example.com"


def test_metrics_missing_required(client):
    bad = {k: v for k, v in METRICS.items() if k != "serverGUID"}
    assert client.post("/metrics", json=bad).status_code == 422


def test_metrics_bad_enum(client):
    bad = dict(METRICS, registrationState=5)
    assert client.put("/metrics", json=bad).status_code == 422


def test_metrics_unknown_key_accepted(client):
    assert client.put("/metrics", json=dict(METRICS, futureField=1)).status_code == 202


def test_metrics_peer_details_object_and_offset_date(client):
    # Real caches send peers[].details as an object and dates with a UTC offset.
    r = client.post("/metrics", json=METRICS)
    assert r.status_code == 202
    got = client.get(f"/metrics/{r.json()['id']}").json()
    assert got["payload"]["peers"][0]["details"]["cache-size"] == 350000000000


def test_metrics_all_fields_are_columns(client):
    from app import db

    r = client.post("/metrics", json=METRICS)
    got = client.get(f"/metrics/{r.json()['id']}").json()
    # every scalar field present in the report is stored in its own column
    for name, col, _ in db.METRIC_FIELDS:
        if name in METRICS:
            expected = METRICS[name]
            expected = int(expected) if isinstance(expected, bool) else expected
            assert got[col] == expected, name
    assert len(db.METRIC_FIELDS) == 86
    assert got["hostname"] == METRICS["hostname"]
    assert got["peers"][0]["address"] == "192.168.1.240"
    assert got["peers"][0]["friendly"] == 1
    assert json.loads(got["peers"][0]["details"])["cache-size"] == 350000000000
    assert got["parents"][0]["guid"] == "AAAA"


def test_metrics_migrates_old_table(tmp_path, monkeypatch):
    import sqlite3

    path = str(tmp_path / "old.db")
    monkeypatch.setenv("CACHING_DB", path)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE metrics_reports (id INTEGER PRIMARY KEY AUTOINCREMENT, received_at TEXT NOT NULL,"
        " report_date TEXT NOT NULL, server_guid TEXT NOT NULL, hostname TEXT NOT NULL, hardware TEXT,"
        " build_version TEXT, active INTEGER, cache_used INTEGER, cache_free INTEGER, cache_limit INTEGER,"
        " bytes_from_cache_to_client INTEGER, bytes_from_origin_to_client INTEGER,"
        " requests_from_client INTEGER, raw_json TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO metrics_reports (received_at, report_date, server_guid, hostname, raw_json)"
        " VALUES ('t', 'd', 'g', 'h', ?)",
        (json.dumps(METRICS),),
    )
    conn.commit()
    conn.close()
    from app import db

    got = db.get_metrics(1)
    assert got["cpu_load"] == METRICS.get("cpuLoad")
    assert got["period"] == METRICS["period"]
    assert got["peers"][0]["port"] == 49461
    db.get_metrics(1)  # a second connect must not duplicate child rows
    assert len(db.get_metrics(1)["peers"]) == 1
