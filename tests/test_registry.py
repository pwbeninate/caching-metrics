"""The cache registry (app/registry.py) and ingest by token (PUT/POST /ingest/<token>)."""
import hashlib
import json
import logging
import pathlib
import re
from urllib.parse import urlsplit

import psycopg
import pytest

METRICS = json.loads((pathlib.Path(__file__).parent.parent / "samples/metrics_report.json").read_text())
G1 = "11111111-AAAA-4AAA-8AAA-000000000001"
G2 = "22222222-BBBB-4BBB-8BBB-000000000002"
ORIGIN = {"origin": "http://testserver"}


def register(client, name="Studio", **extra):
    r = client.post("/api/registry", json={"name": name, **extra}, headers=ORIGIN)
    assert r.status_code == 201, r.text
    return r.json()


def token_of(issued):
    return urlsplit(issued["target_url"]).path.rsplit("/", 1)[1]


def report(guid=G1, **fields):
    return dict(METRICS, serverGUID=guid, **fields)


# ---- Registering -------------------------------------------------------------------


def test_register_returns_the_url_and_declaration_once(client, database_url):
    r = client.post("/api/registry", json={"name": "  Studio  ", "notes": "office"}, headers=ORIGIN)
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["cache"]["name"] == "Studio" and body["cache"]["notes"] == "office"   # trimmed
    assert body["cache"]["server_guid"] is None and body["cache"]["status"] == "active"
    assert re.fullmatch(r"http://testserver/ingest/[0-9a-f]{64}", body["target_url"])
    d = body["declaration"]
    assert d["Type"] == "com.apple.configuration.content-cache.settings"
    assert d["Identifier"] == body["cache"]["declaration_id"]
    assert re.fullmatch(r"[0-9A-F-]{36}", d["ServerToken"])
    assert d["Payload"] == {"ManagementStatusTarget": body["target_url"], "ManagementReportingInterval": 300}
    # only the hash is stored, and the list never shows either
    token = token_of(body)
    with psycopg.connect(database_url) as conn:
        stored = conn.execute("SELECT token_hash FROM cache_tokens").fetchone()[0]
    assert stored == hashlib.sha256(token.encode()).hexdigest() and stored != token
    listing = client.get("/api/registry").text
    assert token not in listing and stored not in listing


def test_target_url_uses_public_base_url(client, monkeypatch):
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://metrics.example.com/")
    assert register(client)["target_url"].startswith("https://metrics.example.com/ingest/")


# A preview's *.vercel.app URL is behind Vercel Deployment Protection, which a cache can't sign in to.
PREVIEW = "https://caching-metrics-git-x-team.vercel.app"


def preview(monkeypatch, base=PREVIEW, env="preview", secret=None):
    monkeypatch.setenv("PUBLIC_BASE_URL", base)
    if env:
        monkeypatch.setenv("VERCEL_ENV", env)
    else:
        monkeypatch.delenv("VERCEL_ENV", raising=False)
    if secret:
        monkeypatch.setenv("VERCEL_AUTOMATION_BYPASS_SECRET", secret)
    else:
        monkeypatch.delenv("VERCEL_AUTOMATION_BYPASS_SECRET", raising=False)


def test_preview_url_carries_the_protection_bypass_secret(client, monkeypatch):
    preview(monkeypatch, secret="s3cret")
    body = register(client)
    assert re.fullmatch(PREVIEW + r"/ingest/[0-9a-f]{64}\?x-vercel-protection-bypass=s3cret", body["target_url"])
    assert body["declaration"]["Payload"]["ManagementStatusTarget"] == body["target_url"]
    assert "warning" not in body
    # a new token's URL carries it too
    issued = client.post(f"/api/registry/{body['cache']['id']}/tokens", headers=ORIGIN).json()
    assert issued["target_url"].endswith("?x-vercel-protection-bypass=s3cret")


def test_bypass_secret_is_percent_encoded(client, monkeypatch):
    preview(monkeypatch, secret="a&b=c d/e")
    assert register(client)["target_url"].endswith("?x-vercel-protection-bypass=a%26b%3Dc%20d%2Fe")


def test_preview_without_a_bypass_secret_warns(client, monkeypatch):
    preview(monkeypatch)
    body = register(client)
    assert urlsplit(body["target_url"]).query == ""
    assert "Vercel Authentication" in body["warning"] and "401" in body["warning"]


@pytest.mark.parametrize("base,env", [("https://metrics-dev.example.com", "preview"),   # custom domains aren't protected
                                      (PREVIEW, "production"), (PREVIEW, None)])
def test_bypass_secret_only_goes_on_protected_preview_urls(client, monkeypatch, base, env):
    preview(monkeypatch, base=base, env=env, secret="s3cret")
    body = register(client)
    assert body["target_url"].startswith(base + "/ingest/") and "s3cret" not in json.dumps(body)
    assert "warning" not in body


@pytest.mark.parametrize("body", [{"name": ""}, {"name": "   "}, {"name": "x" * 101}, {"name": "a", "notes": "n" * 1001},
                                  {"name": "a", "server_guid": G1}, {}])
def test_bad_registrations_are_refused(client, body):
    assert client.post("/api/registry", json=body, headers=ORIGIN).status_code == 422


def test_changes_need_same_origin(client):
    cache = register(client)["cache"]
    for headers in ({}, {"origin": "https://evil.example"}):
        assert client.post("/api/registry", json={"name": "x"}, headers=headers).status_code == 403
        assert client.patch(f"/api/registry/{cache['id']}", json={"name": "y"}, headers=headers).status_code == 403
        assert client.post(f"/api/registry/{cache['id']}/revoke", headers=headers).status_code == 403
        assert client.post(f"/api/registry/{cache['id']}/tokens", headers=headers).status_code == 403
    assert [c["name"] for c in client.get("/api/registry").json()] == ["Studio"]


def test_rename_and_notes(client):
    cid = register(client)["cache"]["id"]
    r = client.patch(f"/api/registry/{cid}", json={"name": "Garage"}, headers=ORIGIN)
    assert r.status_code == 200 and r.json()["name"] == "Garage"
    r = client.patch(f"/api/registry/{cid}", json={"notes": "rack 2"}, headers=ORIGIN)
    assert r.json()["name"] == "Garage" and r.json()["notes"] == "rack 2"
    assert client.patch("/api/registry/999", json={"name": "x"}, headers=ORIGIN).status_code == 404


# ---- Reporting through a token ----------------------------------------------------------


def test_first_report_binds_the_guid_and_shows_on_the_overview(client):
    issued = register(client)
    cid = issued["cache"]["id"]
    assert client.get("/api/caches").json()["caches"][0]["status"] == "never"
    r = client.put(f"/ingest/{token_of(issued)}", json=report())
    assert r.status_code == 202 and set(r.json()) == {"id", "received_at"}
    cache = client.get("/api/registry").json()[0]
    assert cache["server_guid"] == G1 and cache["last_seen_at"]
    assert cache["tokens"][0]["last_used_at"]
    row = client.get("/api/caches").json()["caches"][0]
    assert row["id"] == cid and row["name"] == "Studio" and row["status"] == "ok"
    assert client.get(f"/api/caches/{cid}").json()["cache"]["name"] == "Studio"


def test_post_works_too(client):
    assert client.post(f"/ingest/{token_of(register(client))}", json=report()).status_code == 202


def test_ingest_ignores_the_bypass_query_parameter(client):
    url = f"/ingest/{token_of(register(client))}?x-vercel-protection-bypass=abc"
    assert client.put(url, json=report()).status_code == 202


def test_a_report_from_another_guid_is_refused(client, caplog):
    issued = register(client)
    token = token_of(issued)
    client.put(f"/ingest/{token}", json=report(G1))
    with caplog.at_level(logging.WARNING):
        assert client.put(f"/ingest/{token}", json=report(G2)).status_code == 409
    assert G2 in caplog.text and token not in caplog.text
    assert len(client.get("/metrics").json()) == 1


def test_a_guid_registered_to_another_cache_is_refused(client, db):
    db.insert_metrics(report(G1))           # imported data: a cache registered by its serverGUID, no token
    token = token_of(register(client, "New"))
    assert client.put(f"/ingest/{token}", json=report(G1)).status_code == 409
    assert client.get("/api/registry").json()[1]["server_guid"] is None   # "New" is still unbound


def test_unknown_or_malformed_tokens_get_404_without_parsing(client, caplog):
    register(client)
    with caplog.at_level(logging.WARNING):
        assert client.put("/ingest/" + "0" * 64, json=report()).status_code == 404
        assert client.put("/ingest/not-a-token", json={"junk": True}).status_code == 404
        assert client.put("/ingest/" + "A" * 64, json=report()).status_code == 404    # tokens are lowercase
    assert "422" not in caplog.text


def test_invalid_body_logs_without_the_token(client, caplog):
    token = token_of(register(client))
    with caplog.at_level(logging.WARNING):
        assert client.put(f"/ingest/{token}", json={"hostname": "x"}).status_code == 422
    assert "/ingest/<token>" in caplog.text and token not in caplog.text


# ---- Rotating and revoking --------------------------------------------------------------


def test_rotation_keeps_the_identifier_and_both_tokens_work_until_one_is_revoked(client):
    first = register(client)
    cid = first["cache"]["id"]
    second = client.post(f"/api/registry/{cid}/tokens", headers=ORIGIN)
    assert second.status_code == 201 and second.headers["cache-control"] == "no-store"
    second = second.json()
    assert second["declaration"]["Identifier"] == first["declaration"]["Identifier"]
    assert second["declaration"]["ServerToken"] != first["declaration"]["ServerToken"]
    old, new = token_of(first), token_of(second)
    assert client.put(f"/ingest/{old}", json=report()).status_code == 202
    assert client.put(f"/ingest/{new}", json=report()).status_code == 202
    old_id = first["token"]["id"]
    r = client.post(f"/api/registry/{cid}/tokens/{old_id}/revoke", headers=ORIGIN)
    assert r.status_code == 200 and r.json()["tokens"][0]["revoked_at"]
    assert client.put(f"/ingest/{old}", json=report()).status_code == 404
    assert client.put(f"/ingest/{new}", json=report()).status_code == 202


def test_revoking_a_token_of_another_cache_is_not_found(client):
    a, b = register(client, "A"), register(client, "B")
    url = f"/api/registry/{a['cache']['id']}/tokens/{b['token']['id']}/revoke"
    assert client.post(url, headers=ORIGIN).status_code == 404
    assert client.put(f"/ingest/{token_of(b)}", json=report()).status_code == 202


def test_a_revoked_cache_stops_reporting_and_leaves_the_overview(client):
    issued = register(client)
    cid, token = issued["cache"]["id"], token_of(issued)
    client.put(f"/ingest/{token}", json=report())
    r = client.post(f"/api/registry/{cid}/revoke", headers=ORIGIN)
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    assert client.put(f"/ingest/{token}", json=report()).status_code == 404
    assert client.post(f"/api/registry/{cid}/tokens", headers=ORIGIN).status_code == 409
    assert client.get("/api/caches").json()["caches"] == []
    assert client.get(f"/api/caches/{cid}").status_code == 200     # its reports are kept
    assert client.post("/api/registry/999/tokens", headers=ORIGIN).status_code == 404


def test_overview_counts_caches_that_never_reported(client):
    register(client, "Quiet")
    client.put(f"/ingest/{token_of(register(client, 'Busy'))}", json=report())
    body = client.get("/api/caches").json()
    assert [(c["name"], c["status"]) for c in body["caches"]] == [("Busy", "ok"), ("Quiet", "never")]
    assert body["totals"]["caches"] == 2 and body["totals"]["never"] == 1
    quiet = body["caches"][1]
    assert quiet["age_seconds"] is None and quiet["spark"] == [] and quiet["cache_used"] is None


# ---- The migration ----------------------------------------------------------------------------


def test_migration_registers_a_cache_for_each_guid_already_reported(db, database_url):
    from alembic import command
    from alembic.config import Config

    from app import migrate

    cfg = Config(str(migrate.ROOT / "alembic.ini"))
    cfg.attributes.update(database_url=database_url, skip_logging=True)
    command.downgrade(cfg, "0001")
    try:
        with psycopg.connect(database_url) as conn:
            for guid, host, when in ((G1, "old-name", "2026-01-01"), (G1, "new-name", "2026-02-01"), (G2, "b", "2026-03-01")):
                conn.execute(
                    "INSERT INTO metrics_reports (received_at, version, report_date, hostname, hardware, server_guid,"
                    " payload) VALUES (%s, 1, 'd', %s, 'Mac', %s, '{}')", (when + "T00:00:00Z", host, guid))
        command.upgrade(cfg, "head")
        with psycopg.connect(database_url) as conn:
            caches = conn.execute("SELECT name, server_guid, created_at::date::text, last_seen_at::date::text "
                                  "FROM caches ORDER BY server_guid").fetchall()
            unlinked = conn.execute("SELECT count(*) FROM metrics_reports WHERE cache_id IS NULL").fetchone()[0]
        assert caches == [("new-name", G1, "2026-01-01", "2026-02-01"), ("b", G2, "2026-03-01", "2026-03-01")]
        assert unlinked == 0
    finally:
        command.upgrade(cfg, "head")
