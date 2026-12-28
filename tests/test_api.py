import json
import pathlib
from datetime import datetime, timedelta, timezone

import pytest

METRICS = json.loads((pathlib.Path(__file__).parent.parent / "samples/metrics_report.json").read_text())
G1 = "11111111-AAAA-4AAA-8AAA-000000000001"
G2 = "22222222-BBBB-4BBB-8BBB-000000000002"


@pytest.fixture()
def env(client, db):
    return client, db


def add(db, guid, minutes_ago, **fields):
    report = dict(METRICS, serverGUID=guid, hostname=f"host-{guid[:2]}", **fields)
    t = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    db.insert_metrics(report, received_at=t.isoformat())


def cid(db, guid):
    """The registry id of the cache with this serverGUID (registered by its first report)."""
    with db.transaction() as conn:
        return conn.execute("SELECT id FROM caches WHERE server_guid = %s", (guid,)).fetchone()["id"]


def test_empty_fleet(env):
    client, _ = env
    body = client.get("/api/caches").json()
    assert body["caches"] == []
    assert body["totals"]["caches"] == 0
    assert body["totals"]["bytes_served_24h"] is None


def test_fleet_summary_and_status(env):
    client, db = env
    add(db, G1, 1)                              # fresh, active
    add(db, G2, 1, active=False)                # fresh, inactive
    add(db, "33333333-CCCC-4CCC-8CCC-000000000003", 25 * 60)  # silent for 25 h
    body = client.get("/api/caches").json()
    status = {c["server_guid"][:2]: c["status"] for c in body["caches"]}
    assert status == {"11": "ok", "22": "inactive", "33": "stale"}
    assert body["totals"]["caches"] == 3
    assert body["totals"]["stale"] == 1 and body["totals"]["inactive"] == 1
    assert body["caches"][0]["spark"]


def test_stale_only_after_max_reporting_interval(env):
    client, db = env
    add(db, G1, 23 * 60, period=60)   # 23 h old: still within the 24 h maximum interval
    add(db, G2, 25 * 60, period=60)   # 25 h old: not reporting
    s = {c["server_guid"][:2]: c["status"] for c in client.get("/api/caches").json()["caches"]}
    assert s == {"11": "ok", "22": "stale"}


def test_bytes_served_sums_sources_in_last_24h(env):
    client, db = env
    clean = {k: None for k in ("bytesFromCacheToClient", "bytesFromOriginToClient",
                               "bytesFromPeerToClient", "bytesFromParentToClient")}
    def put(guid, mins, **f):
        r = {k: v for k, v in dict(METRICS, serverGUID=guid, **f).items()
             if k not in clean or k in f}
        for k in clean:
            if k not in f:
                r.pop(k, None)
        db.insert_metrics(r, received_at=(datetime.now(timezone.utc) - timedelta(minutes=mins)).isoformat())
    put(G1, 5, bytesFromCacheToClient=100, bytesFromOriginToClient=20)
    put(G2, 5, bytesFromPeerToClient=3)
    put(G1, 60 * 30, bytesFromCacheToClient=999)   # older than 24h, excluded
    assert client.get("/api/caches").json()["totals"]["bytes_served_24h"] == 123


def test_cache_detail(env):
    client, db = env
    add(db, G1, 2)
    body = client.get(f"/api/caches/{cid(db, G1)}").json()
    assert body["server_guid"] == G1
    assert body["peers"][0]["address"] == "192.168.1.240"
    assert body["payload"]["hostname"] == "host-11"
    assert body["status"] == "ok"
    assert body["cache"] == {"id": cid(db, G1), "name": "host-11", "status": "active"}
    assert client.get("/api/caches/999").status_code == 404


LAB_DETAILS = ("Movies : 2186530223, iOS Software : 853552611, iCloud : 1229286956, Other : 4134976492, "
               "Mac Software : 36652976")   # a real cache's cacheDetails


def test_parse_cache_details_ranks_largest_first_with_other_last():
    from app.db import parse_cache_details
    parsed = parse_cache_details(LAB_DETAILS)
    assert [p["type"] for p in parsed] == ["Movies", "iCloud", "iOS Software", "Mac Software", "Other"]
    assert parsed[0] == {"type": "Movies", "bytes": 2186530223}
    assert sum(p["bytes"] for p in parsed) == 8440999258   # the same as that report's cacheUsed


def test_parse_cache_details_without_a_breakdown_is_none():
    from app.db import parse_cache_details
    for text in (None, "", "unavailable", " : 5", "Movies : lots"):
        assert parse_cache_details(text) is None, text


def test_parse_cache_details_skips_junk_and_zeros_and_sums_repeats():
    from app.db import parse_cache_details
    assert parse_cache_details("Books : 0, Music : 3, junk, Music:4 , iCloud : 1") == [
        {"type": "Music", "bytes": 7}, {"type": "iCloud", "bytes": 1}]


def test_cache_detail_includes_content_types(env):
    client, db = env
    add(db, G1, 2, cacheDetails=LAB_DETAILS)
    add(db, G2, 2)                                   # the sample report says "unavailable"
    body = client.get(f"/api/caches/{cid(db, G1)}").json()
    assert body["cache_details"] == LAB_DETAILS
    assert [c["type"] for c in body["content_types"]][0] == "Movies"
    assert client.get(f"/api/caches/{cid(db, G2)}").json()["content_types"] is None


def test_series_range_and_bucketing(env):
    client, db = env
    for m in (1, 4, 7):          # separate buckets at both 60 s and 120 s
        add(db, G1, m, cacheUsed=100 * m)
    add(db, G1, 180, cacheUsed=7)  # three hours ago
    s = client.get(f"/api/caches/{cid(db, G1)}/series?range=1h").json()
    assert s["bucket_seconds"] == 60 and s["range"] == "1h"
    assert len(s["t"]) == 3                           # the 3 h old report is outside 1h
    assert s["series"]["cache_used"] == [700, 400, 100]            # oldest first
    assert len(client.get(f"/api/caches/{cid(db, G1)}/series?range=6h").json()["t"]) == 4
    assert len(client.get(f"/api/caches/{cid(db, G1)}/series?range=all").json()["t"]) == 4


def test_gauges_average_and_counters_sum_within_a_bucket(env):
    client, db = env
    base = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(hours=2)
    for i, (used, b) in enumerate([(100, 10), (300, 20)]):   # same 5 minute bucket
        r = dict(METRICS, serverGUID=G1, cacheUsed=used, bytesFromCacheToClient=b)
        db.insert_metrics(r, received_at=(base + timedelta(seconds=i)).isoformat())
    s = client.get(f"/api/caches/{cid(db, G1)}/series?range=24h").json()
    idx = [i for i, v in enumerate(s["series"]["bytes_from_cache_to_client"]) if v == 30]
    assert len(idx) == 1
    assert s["series"]["cache_used"][idx[0]] == 200      # average


def test_counters_absent_are_null_not_zero(env):
    client, db = env
    r = {k: v for k, v in METRICS.items() if not k.startswith(("bytes", "requests", "replies"))}
    db.insert_metrics(dict(r, serverGUID=G1))
    s = client.get(f"/api/caches/{cid(db, G1)}/series").json()
    assert s["series"]["bytes_from_cache_to_client"] == [None]
    assert s["available"]["bytes_from_cache_to_client"] is False
    assert s["available"]["cache_used"] is True


def test_series_rejects_bad_range_and_unknown_cache(env):
    client, db = env
    add(db, G1, 1)
    assert client.get(f"/api/caches/{cid(db, G1)}/series?range=1y").status_code == 422
    assert client.get("/api/caches/999/series").status_code == 404


def test_cache_id_must_be_an_integer(env):
    client, db = env
    add(db, G1, 1)
    for path in ("/api/caches/x' OR '1'='1", "/api/caches/x' OR '1'='1/series", f"/api/caches/{G1}"):
        assert client.get(path).status_code == 422
    assert client.get("/api/caches").json()["totals"]["caches"] == 1   # table still intact


def test_dashboard_is_served_and_root_redirects(env):
    client, _ = env
    assert client.get("/", follow_redirects=False).headers["location"] == "/dashboard/"
    assert client.get("/dashboard/").status_code == 200
    assert client.get("/healthz").json() == {"ok": True}


def _put(db, guid, mins, **fields):
    """Insert a report that has only the given traffic counters."""
    drop = {k for k in METRICS if k.startswith(("bytes", "requests", "replies"))}
    r = {k: v for k, v in dict(METRICS, serverGUID=guid).items() if k not in drop}
    r.update(fields)
    db.insert_metrics(r, received_at=(datetime.now(timezone.utc) - timedelta(minutes=mins)).isoformat())


def test_served_24h_breakdown_groups_parents_and_peers(env):
    client, db = env
    _put(db, G1, 5, bytesFromCacheToClient=800, bytesFromOriginToClient=100,
         bytesFromParentToClient=30, bytesFromPeerToClient=20)
    _put(db, G2, 5, bytesFromCacheToClient=50)
    t = client.get("/api/caches").json()["totals"]
    assert t["served_24h"] == {"cache": 850, "origin": 100, "peers_parents": 50}
    assert t["bytes_served_24h"] == 1000
    assert sum(t["served_24h"].values()) == t["bytes_served_24h"]   # the bar adds up to the number


def test_served_24h_missing_sources_are_null(env):
    client, db = env
    _put(db, G1, 5, bytesFromCacheToClient=10)
    t = client.get("/api/caches").json()["totals"]
    assert t["served_24h"] == {"cache": 10, "origin": None, "peers_parents": None}
    _put(db, G2, 5, bytesFromParentToClient=7)   # parent only: still counts as peers_parents
    assert client.get("/api/caches").json()["totals"]["served_24h"]["peers_parents"] == 7


def test_served_24h_excludes_reports_older_than_a_day(env):
    client, db = env
    _put(db, G1, 5, bytesFromCacheToClient=1)
    _put(db, G1, 60 * 30, bytesFromCacheToClient=999, bytesFromOriginToClient=999)
    t = client.get("/api/caches").json()["totals"]
    assert t["served_24h"] == {"cache": 1, "origin": None, "peers_parents": None}


def test_served_24h_with_no_traffic_anywhere(env):
    client, db = env
    _put(db, G1, 5)
    t = client.get("/api/caches").json()["totals"]
    assert t["bytes_served_24h"] is None
    assert t["served_24h"] == {"cache": None, "origin": None, "peers_parents": None}
