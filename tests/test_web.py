"""Security headers (app/security.py), request ids and JSON logs (app/logs.py), and docs off in production."""
import io
import json
import logging
import os
import pathlib
import subprocess
import sys

import pytest

from app import logs, security

ROOT = pathlib.Path(__file__).parent.parent
METRICS = json.loads((ROOT / "samples/metrics_report.json").read_text())


@pytest.mark.parametrize("path", ["/healthz", "/dashboard/", "/dashboard/js/main.js", "/api/caches", "/no-such-route"])
def test_every_response_gets_the_security_headers(client, path):
    r = client.get(path)
    assert r.headers["content-security-policy"] == security.CSP
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "same-origin"     # not no-referrer: see app/security.py
    assert r.headers["x-frame-options"] == "DENY"
    assert "strict-transport-security" not in r.headers      # plain http here


def test_refused_requests_get_them_too(client):
    r = client.put("/ingest/" + "0" * 64, content=b"x" * 2_000_001, headers={"content-type": "application/json"})
    assert r.status_code == 413 and r.headers["x-content-type-options"] == "nosniff"


def test_hsts_over_https(client):
    r = client.get("/healthz", headers={"x-forwarded-proto": "https"})
    assert r.headers["strict-transport-security"].startswith("max-age=")


def test_docs_pages_load_their_cdn_assets(client):
    for path in ("/docs", "/redoc"):
        r = client.get(path)
        assert r.status_code == 200 and "content-security-policy" not in r.headers
        assert r.headers["x-content-type-options"] == "nosniff"


def test_docs_are_off_in_vercel_production():
    code = "from app.main import app; print(app.docs_url, app.redoc_url, app.openapi_url)"
    out = lambda env: subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                                     env={**os.environ, **env}, check=True).stdout.split()
    assert out({"VERCEL_ENV": "production"}) == ["None", "None", "None"]
    assert out({"VERCEL_ENV": "preview"}) == ["/docs", "/redoc", "/openapi.json"]


# ---- Request ids -----------------------------------------------------------------------


def test_request_id_comes_from_vercel_or_is_made_up(client):
    vid = "iad1::iad1::abcd1-1798234813219-561b5373a040"
    assert client.get("/healthz", headers={"x-vercel-id": vid}).headers["x-request-id"] == vid
    made_up = client.get("/healthz").headers["x-request-id"]
    assert len(made_up) == 16 and made_up != client.get("/healthz").headers["x-request-id"]
    odd = client.get("/healthz", headers={"x-vercel-id": "evil\" value"}).headers["x-request-id"]
    assert odd != "evil\" value" and len(odd) == 16


@pytest.fixture()
def json_logs(monkeypatch):
    """The app's logger switched to JSON, as on Vercel, writing to a buffer; restored afterwards."""
    logger = logging.getLogger(logs.APP_LOGGER)
    saved = (logger.handlers[:], logger.level, logger.propagate)
    monkeypatch.setenv("LOG_FORMAT", "json")
    logs.setup()
    buf = io.StringIO()
    (handler,) = json_handlers()
    assert handler.stream is sys.stderr
    handler.setStream(buf)
    yield buf
    logger.handlers[:], logger.level, logger.propagate = saved


def json_handlers():
    """Ours, not the capture handlers pytest adds."""
    return [h for h in logging.getLogger(logs.APP_LOGGER).handlers if isinstance(h.formatter, logs.JsonFormatter)]


def lines(text):
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_json_logs_carry_the_level_and_request_id(client, json_logs):
    vid = "iad1::req-1"
    # an unknown token logs a warning from a sync route, which runs in a worker thread
    assert client.put("/ingest/" + "0" * 64, json={"x": 1}, headers={"x-vercel-id": vid}).status_code == 422
    assert client.put("/ingest/" + "1" * 64, json=METRICS,
                      headers={"x-vercel-id": vid}).status_code == 404
    logging.getLogger(logs.APP_LOGGER).info("outside a request")
    text = json_logs.getvalue()
    got = lines(text)
    assert [g["level"] for g in got] == ["warning", "warning", "info"]
    assert all(g["request_id"] == vid and g["logger"] == logs.APP_LOGGER for g in got[:2])
    assert "ingest refused: unknown or revoked token" in got[1]["message"]
    assert "1" * 64 not in text and "0" * 64 not in text
    assert got[2]["message"] == "outside a request" and "request_id" not in got[2]


def test_info_lines_survive_the_server_raising_the_level(client, db, json_logs, monkeypatch):
    """What happened on Vercel: after import, the runtime set the app logger to WARNING, and the retention
    job's INFO line was dropped. The next request puts it back."""
    logging.getLogger(logs.APP_LOGGER).setLevel(logging.WARNING)
    monkeypatch.setenv("CRON_SECRET", "c" * 32)
    assert client.post("/internal/jobs/retention", headers={"authorization": "Bearer " + "c" * 32}).status_code == 200
    got = lines(json_logs.getvalue())
    assert [g["level"] for g in got] == ["info"] and got[0]["message"].startswith("retention: ")


def test_handlers_come_back_if_the_server_replaces_them(client, json_logs):
    logging.getLogger(logs.APP_LOGGER).handlers[:] = []
    client.get("/healthz")
    assert len(json_handlers()) == 1


def test_json_logs_on_vercel_by_default():
    assert logs.wants_json({"VERCEL": "1"})
    assert not logs.wants_json({"VERCEL": "1", "LOG_FORMAT": "text"})
    assert logs.wants_json({"LOG_FORMAT": "JSON"})
    assert not logs.wants_json({})


def test_setup_is_idempotent(json_logs):
    logs.setup()
    logs.setup()
    assert len(json_handlers()) == 1
