import json
import pathlib

import pytest

SAMPLE = json.loads((pathlib.Path(__file__).parent.parent / "samples/sample.json").read_text())
METRICS = json.loads((pathlib.Path(__file__).parent.parent / "samples/metrics_report.json").read_text())
KEY = "k" * 40


@pytest.fixture()
def client(client, monkeypatch):
    """Both older ingest routes on: open /metrics, and /upload with a bearer key."""
    monkeypatch.setenv("CACHING_OPEN_INGEST", "1")
    monkeypatch.setenv("UPLOAD_API_KEY", KEY)
    client.headers["authorization"] = f"Bearer {KEY}"
    return client


def test_upload_needs_the_key(client, monkeypatch):
    assert client.post("/upload", json=SAMPLE, headers={"authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/upload", json=SAMPLE, headers={"authorization": ""}).status_code == 401
    monkeypatch.delenv("UPLOAD_API_KEY")
    assert client.post("/upload", json=SAMPLE).status_code == 404          # off without a key


def test_open_ingest_is_off_by_default_and_on_vercel(client, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    assert client.put("/metrics", json=METRICS).status_code == 404
    monkeypatch.delenv("VERCEL")
    monkeypatch.delenv("CACHING_OPEN_INGEST")
    assert client.put("/metrics", json=METRICS).status_code == 404
    assert client.post("/metrics", json={"not": "a report"}).status_code == 404   # refused before parsing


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
            assert got[col] == METRICS[name] and type(got[col]) is type(METRICS[name]), name
    assert len(db.METRIC_FIELDS) == 86
    assert got["hostname"] == METRICS["hostname"]
    assert got["peers"][0]["address"] == "192.168.1.240"
    assert got["peers"][0]["friendly"] is True
    assert json.loads(got["peers"][0]["details"])["cache-size"] == 350000000000
    assert got["parents"][0]["guid"] == "AAAA"
