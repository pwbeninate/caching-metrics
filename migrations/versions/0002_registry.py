"""Cache registry and ingest tokens.

A cache is registered before it reports: it gets a name and one or more tokens, and reports to
/ingest/<token>. Only a SHA-256 hash of each token is stored. The first report through a token records
the cache's serverGUID; every report row now belongs to a registered cache (metrics_reports.cache_id).

Reports that already exist are kept: each serverGUID among them becomes a registered cache, named after
its latest hostname, with no tokens yet.

This migration isn't backward compatible (a deployment running the previous code can't insert reports
once cache_id is NOT NULL). That's acceptable only because production had no traffic when it was written.

Revision ID: 0002
Revises: 0001
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE caches (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name           TEXT NOT NULL,
    notes          TEXT NOT NULL DEFAULT '',
    server_guid    TEXT UNIQUE,
    status         TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked')),
    declaration_id UUID NOT NULL DEFAULT gen_random_uuid(),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at   TIMESTAMPTZ
)""")
    op.execute("""
CREATE TABLE cache_tokens (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cache_id     BIGINT NOT NULL REFERENCES caches (id) ON DELETE CASCADE,
    token_hash   TEXT NOT NULL UNIQUE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_used_at TIMESTAMPTZ,
    revoked_at   TIMESTAMPTZ
)""")
    op.execute("CREATE INDEX cache_tokens_cache ON cache_tokens (cache_id)")

    op.execute("ALTER TABLE metrics_reports ADD COLUMN cache_id BIGINT REFERENCES caches (id)")
    op.execute("""
INSERT INTO caches (name, server_guid, created_at, last_seen_at)
SELECT latest.hostname, g.server_guid, g.first_at, g.last_at
FROM (SELECT server_guid, min(received_at) AS first_at, max(received_at) AS last_at
      FROM metrics_reports GROUP BY server_guid) g
CROSS JOIN LATERAL (SELECT hostname FROM metrics_reports m
                    WHERE m.server_guid = g.server_guid ORDER BY id DESC LIMIT 1) latest""")
    op.execute("UPDATE metrics_reports m SET cache_id = c.id FROM caches c WHERE c.server_guid = m.server_guid")
    op.execute("ALTER TABLE metrics_reports ALTER COLUMN cache_id SET NOT NULL")
    op.execute("CREATE INDEX metrics_cache_id ON metrics_reports (cache_id, id)")
    op.execute("CREATE INDEX metrics_cache_received ON metrics_reports (cache_id, received_at)")


def downgrade() -> None:
    op.execute("ALTER TABLE metrics_reports DROP COLUMN cache_id")
    op.execute("DROP TABLE cache_tokens")
    op.execute("DROP TABLE caches")
