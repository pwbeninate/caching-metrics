"""Fill a database with synthetic reports so the dashboard has something to show.

    DATABASE_URL=postgresql://user:password@host/caching_demo uv run python scripts/seed_demo.py

Three caches over 24 hours: one healthy and busy, one nearly full, one that stopped
reporting. Traffic counters follow Apple's schema (per-report deltas). Applies migrations first.
Refuses any database whose name doesn't end in "_demo" unless --force is given, so demo data
can't land in the real one.
"""
import argparse
import math
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from psycopg.conninfo import conninfo_to_dict  # noqa: E402

from app import db, migrate  # noqa: E402

GB = 1024 ** 3
STEP = 300  # seconds between reports


def cache_details(used: int, mix: dict) -> str:
    """cacheDetails as real caches send it ("Movies : 2186530223, iCloud : ..."). Shares come from
    mix, and Other takes the rest, so the types add up to cacheUsed as they do on a real cache."""
    parts = {k: int(used * share) for k, share in mix.items()}
    parts["Other"] = used - sum(parts.values())
    return ", ".join(f"{k} : {v}" for k, v in parts.items())


def make_report(c: dict, t: datetime, i: int, n: int, rng: random.Random) -> dict:
    hour = t.astimezone().hour + t.minute / 60
    busy = max(0.0, math.sin((hour - 6) / 24 * 2 * math.pi)) * c["load"]  # peaks mid-afternoon
    clients = int(busy * rng.uniform(6, 14))
    traffic = c["traffic"] and clients > 0
    limit = c["limit"]
    used = int(c["used0"] + (c["used1"] - c["used0"]) * i / max(n - 1, 1))
    free = (limit - used) if limit else int(c["disk_free"] - (used - c["used0"]))
    r = {
        "version": 1,
        "reportDate": t.astimezone().isoformat(timespec="seconds"),
        "hostname": c["hostname"],
        "hardware": c["hardware"],
        "serverGUID": c["guid"],
        "buildVersion": "265.40.2",
        "active": c["active"],
        "activated": True,
        "registrationState": 1,
        "tetheratorStatus": 0,
        "restrictedMedia": False,
        "cacheUsed": used,
        "actualCacheUsed": used,
        "cacheFree": free,
        "cacheLimit": limit,
        "cacheDetails": cache_details(used, c["mix"]) if c["mix"] else "unavailable",
        "connectedClients": clients,
        "peakClients": clients + rng.randint(0, 3),
        "cpuLoad": round(0.3 + busy * 0.6 + rng.uniform(0, 0.4), 2),
        "period": STEP,
        "reportPeriod": STEP,
        "publicAddress": c["public"],
        "privateAddresses": c["private"],
        "port": 49159,
        "allowPersonalCaching": True,
        "allowSharedCaching": True,
        "localSubnetsOnly": True,
        "parentSelectionPolicy": "round-robin",
        "parents": [],
        "peers": [
            {"address": p, "port": 49461, "guid": str(uuid.uuid5(uuid.NAMESPACE_DNS, p)).upper(),
             "healthy": True, "friendly": True, "version": "251",
             "details": {"cache-size": 350 * 10 ** 9, "ac-power": True, "local-network": [{"speed": 2500, "wired": True}]}}
            for p in c["peers"]
        ],
        "recentErrors": "",
    }
    if traffic:
        mb = 1024 ** 2
        hits = clients * rng.uniform(40, 180) * mb
        misses = clients * rng.uniform(5, 40) * mb * (1.6 - c["hit_rate"])
        r.update({
            "bytesFromCacheToClient": int(hits),
            "bytesFromOriginToClient": int(misses),
            "bytesFromPeerToClient": int(misses * rng.uniform(0, 0.4)) if c["peers"] else 0,
            "bytesFromParentToClient": 0,
            "requestsFromClient": int(clients * rng.uniform(20, 90)),
            "requestsFromPeer": rng.randint(0, 12) if c["peers"] else 0,
            "requestsFromChild": 0,
        })
    return r


CACHES = [
    dict(hostname="studio-lab.example.com", hardware="Mac14,13", guid="11111111-AAAA-4AAA-8AAA-000000000001",
         active=True, load=1.0, traffic=True, hit_rate=0.85, limit=0, used0=40 * GB, used1=96 * GB,
         disk_free=400 * GB, public="203.0.113.5", private="192.168.1.88", peers=["192.168.1.240"], age=0,
         mix={"iOS Software": 0.38, "Mac Software": 0.27, "iCloud": 0.16, "Movies": 0.09, "Music": 0.03}),
    dict(hostname="mini-branch.example.com", hardware="Mac14,3", guid="22222222-BBBB-4BBB-8BBB-000000000002",
         active=True, load=0.6, traffic=True, hit_rate=0.6, limit=200 * GB, used0=170 * GB, used1=196 * GB,
         disk_free=0, public="198.51.100.9", private="10.20.0.4", peers=[], age=0,
         mix={"Mac Software": 0.55, "iOS Software": 0.30, "Books": 0.01}),
    dict(hostname="old-macbook.example.com", hardware="MacBookPro16,1", guid="33333333-CCCC-4CCC-8CCC-000000000003",
         active=False, load=0.2, traffic=False, hit_rate=0.5, limit=0, used0=10 * GB, used1=12 * GB,
         disk_free=90 * GB, public="198.51.100.77", private="10.20.0.9", peers=[], age=6 * 3600, mix=None),
]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=int, default=24)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--force", action="store_true", help="allow a database whose name doesn't end in _demo")
    args = ap.parse_args(argv)

    name = conninfo_to_dict(db.database_url()).get("dbname", "")
    if not name.endswith("_demo") and not args.force:
        print(f"error: refusing to add demo data to {db.describe_database()}. Use a database whose name "
              "ends in _demo (or pass --force).", file=sys.stderr)
        return 1
    migrate.upgrade()

    rng = random.Random(args.seed)
    now = datetime.now(timezone.utc)
    total = 0
    for c in CACHES:
        end = now - timedelta(seconds=c["age"])
        n = args.hours * 3600 // STEP
        with db.transaction() as conn:
            for i in range(n):
                t = end - timedelta(seconds=STEP * (n - 1 - i))
                db.insert_metrics_with(conn, make_report(c, t, i, n, rng), received_at=t)
                total += 1
    print(f"Inserted {total} reports for {len(CACHES)} caches into {db.describe_database()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
