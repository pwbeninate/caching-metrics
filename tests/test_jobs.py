"""Scheduled jobs (app/jobs.py): retention, called by Vercel Schedules with CRON_SECRET."""
import json
import pathlib
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

ROOT = pathlib.Path(__file__).parent.parent
METRICS = json.loads((ROOT / "samples/metrics_report.json").read_text())
UPLOAD = json.loads((ROOT / "samples/sample.json").read_text())
SECRET = "c" * 32
AUTH = {"authorization": f"Bearer {SECRET}"}
URL = "/internal/jobs/retention"


@pytest.fixture()
def client(client, monkeypatch):
    monkeypatch.setenv("CRON_SECRET", SECRET)
    for name in ("RETENTION_DAYS", "RETENTION_PAYLOAD_DAYS"):
        monkeypatch.delenv(name, raising=False)
    return client


def days_ago(n):
    return datetime.now(timezone.utc) - timedelta(days=n)


def counts(url):
    with psycopg.connect(url) as conn:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                for t in ("metrics_reports", "metrics_peers", "metrics_parents", "uploads")}


def test_off_without_cron_secret(client, monkeypatch):
    monkeypatch.delenv("CRON_SECRET")
    assert client.post(URL, headers=AUTH).status_code == 404


@pytest.mark.parametrize("headers", [{}, {"authorization": "Bearer wrong"}, {"authorization": SECRET},
                                     {"authorization": f"bearer {SECRET}x"}])
def test_needs_the_secret(client, headers):
    assert client.post(URL, headers=headers).status_code == 401


def test_only_post(client):
    assert client.get(URL, headers=AUTH).status_code == 405


def test_clears_old_payloads_and_deletes_older_reports(client, db, database_url):
    assert METRICS.get("peers") or METRICS.get("parents"), "the sample should have child rows"
    keep = db.insert_metrics(METRICS, received_at=days_ago(1))["id"]
    trim = db.insert_metrics(METRICS, received_at=days_ago(31))["id"]
    gone = db.insert_metrics(METRICS, received_at=days_ago(181))["id"]
    db.insert_upload(UPLOAD, received_at=days_ago(181))
    db.insert_upload(UPLOAD, received_at=days_ago(1))
    before = counts(database_url)

    r = client.post(URL, headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"reports_deleted": 1, "payloads_cleared": 1, "uploads_deleted": 1,
                        "payload_days": 30, "delete_days": 180}
    assert db.get_metrics(gone) is None
    assert db.get_metrics(trim)["payload"] is None
    trimmed = db.get_metrics(trim)
    assert trimmed["server_guid"] == METRICS["serverGUID"]            # its columns and child rows stay
    assert db.get_metrics(keep)["payload"]["serverGUID"] == METRICS["serverGUID"]
    after = counts(database_url)
    children = (len(METRICS.get("peers") or []), len(METRICS.get("parents") or []))
    assert after["metrics_reports"] == before["metrics_reports"] - 1
    assert (after["metrics_peers"], after["metrics_parents"]) == (2 * children[0], 2 * children[1])
    assert after["uploads"] == 1

    # running again changes nothing
    assert client.post(URL, headers=AUTH).json()["reports_deleted"] == 0
    assert client.post(URL, headers=AUTH).json()["payloads_cleared"] == 0


def test_dashboard_still_reads_a_cache_whose_latest_payload_was_cleared(client, db):
    db.insert_metrics(METRICS, received_at=days_ago(40))
    assert client.post(URL, headers=AUTH).json()["payloads_cleared"] == 1
    cache = client.get("/api/caches").json()["caches"][0]
    r = client.get(f"/api/caches/{cache['id']}")
    assert r.status_code == 200
    assert client.get(f"/api/caches/{cache['id']}/series?range=all").status_code == 200


def test_days_come_from_the_environment(client, db, monkeypatch):
    db.insert_metrics(METRICS, received_at=days_ago(3))
    db.insert_metrics(METRICS, received_at=days_ago(8))
    monkeypatch.setenv("RETENTION_PAYLOAD_DAYS", "2")
    monkeypatch.setenv("RETENTION_DAYS", "7")
    assert client.post(URL, headers=AUTH).json() == {"reports_deleted": 1, "payloads_cleared": 1, "uploads_deleted": 0,
                                                     "payload_days": 2, "delete_days": 7}


@pytest.mark.parametrize("value", ["0", "-3", "ten", "1.5"])
def test_bad_days_fail_without_deleting(client, db, monkeypatch, caplog, value):
    rid = db.insert_metrics(METRICS, received_at=days_ago(400))["id"]
    monkeypatch.setenv("RETENTION_DAYS", value)
    r = client.post(URL, headers=AUTH)
    assert r.status_code == 500 and "RETENTION_DAYS" in r.json()["detail"]
    assert "RETENTION_DAYS must be a whole number" in caplog.text
    assert db.get_metrics(rid) is not None
