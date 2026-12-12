"""Initial Postgres schema.

The metrics_reports columns are written out here on purpose, not generated from the model at
import time: a migration has to keep meaning the same thing after the model changes. When a field
is added to app/metrics_models.py, add a migration with the new column; tests/test_schema.py fails
until you do.

Revision ID: 0001
Revises:
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
CREATE TABLE metrics_reports (
    id                               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    received_at                      TIMESTAMPTZ NOT NULL,
    version                          BIGINT NOT NULL,
    report_date                      TEXT NOT NULL,
    creation_date                    TEXT,
    hostname                         TEXT NOT NULL,
    hardware                         TEXT NOT NULL,
    memory_size                      BIGINT,
    hardware_uuid                    TEXT,
    serial_number                    TEXT,
    build_version                    TEXT,
    connected_clients                BIGINT,
    unique_clients                   BIGINT,
    peak_clients                     BIGINT,
    number_of_cache_entries          BIGINT,
    transactions                     BIGINT,
    recent_errors                    TEXT,
    cpu_load                         DOUBLE PRECISION,
    report_period                    BIGINT,
    assets_less_than10_m             BIGINT,
    assets_from10to100_m             BIGINT,
    assets_from100_mto1_g            BIGINT,
    assets_more_than1_g              BIGINT,
    average_asset_size_in_m          BIGINT,
    server_guid                      TEXT NOT NULL,
    registration_state               BIGINT,
    registration_started             TEXT,
    registration_error               BIGINT,
    actual_cache_used                BIGINT,
    startup_status                   BOOLEAN,
    restricted_media                 BOOLEAN,
    tetherator_status                BIGINT,
    active                           BOOLEAN,
    activated                        BOOLEAN,
    cache_details                    TEXT,
    cache_free                       BIGINT,
    cache_limit                      BIGINT,
    cache_used                       BIGINT,
    public_address                   TEXT,
    port                             BIGINT,
    private_addresses                TEXT,
    personal_cache_free              BIGINT,
    personal_cache_used              BIGINT,
    personal_cache_limit             BIGINT,
    allow_personal_caching           BOOLEAN,
    allow_shared_caching             BOOLEAN,
    allow_tethered_caching           BOOLEAN,
    listen_ranges_only               BOOLEAN,
    local_subnets_only               BOOLEAN,
    peer_local_subnets_only          BOOLEAN,
    listen_ranges                    TEXT,
    parent_selection_policy          TEXT,
    period                           BIGINT,
    bytes_dropped                    BIGINT,
    bytes_from_cache_to_child        BIGINT,
    bytes_from_cache_to_client       BIGINT,
    bytes_from_cache_to_peer         BIGINT,
    bytes_from_origin_to_child       BIGINT,
    bytes_from_origin_to_client      BIGINT,
    bytes_from_origin_to_peer        BIGINT,
    bytes_from_parent_to_child       BIGINT,
    bytes_from_parent_to_client      BIGINT,
    bytes_from_parent_to_peer        BIGINT,
    bytes_from_peer_to_child         BIGINT,
    bytes_from_peer_to_client        BIGINT,
    bytes_imported_by_http           BIGINT,
    bytes_imported_by_xpc            BIGINT,
    bytes_purged_total               BIGINT,
    bytes_purged_younger_than1_day   BIGINT,
    bytes_purged_younger_than7_days  BIGINT,
    bytes_purged_younger_than30_days BIGINT,
    imports_by_http                  BIGINT,
    imports_by_xpc                   BIGINT,
    replies_from_cache_to_child      BIGINT,
    replies_from_cache_to_client     BIGINT,
    replies_from_cache_to_peer       BIGINT,
    replies_from_origin_to_child     BIGINT,
    replies_from_origin_to_client    BIGINT,
    replies_from_origin_to_peer      BIGINT,
    replies_from_parent_to_child     BIGINT,
    replies_from_parent_to_client    BIGINT,
    replies_from_parent_to_peer      BIGINT,
    replies_from_peer_to_child       BIGINT,
    replies_from_peer_to_client      BIGINT,
    requests_from_child              BIGINT,
    requests_from_client             BIGINT,
    requests_from_peer               BIGINT,
    requests_rejected_for_no_space   BIGINT,
    payload                          JSONB NOT NULL
)""")
    op.execute("CREATE INDEX metrics_guid_id ON metrics_reports (server_guid, id)")
    op.execute("CREATE INDEX metrics_guid_received ON metrics_reports (server_guid, received_at)")
    op.execute("CREATE INDEX metrics_received ON metrics_reports (received_at)")

    for table, extra in (("metrics_parents", ""), ("metrics_peers", "    friendly  BOOLEAN,\n")):
        op.execute(f"""
CREATE TABLE {table} (
    id        BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id BIGINT NOT NULL REFERENCES metrics_reports (id) ON DELETE CASCADE,
    address   TEXT,
    port      INTEGER,
    guid      TEXT,
    healthy   BOOLEAN,
{extra}    version   TEXT,
    details   TEXT
)""")
        op.execute(f"CREATE INDEX {table}_report ON {table} (report_id)")

    op.execute("""
CREATE TABLE uploads (
    id                              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    received_at                     TIMESTAMPTZ NOT NULL,
    udid                            TEXT,
    command_uuid                    TEXT,
    status                          TEXT NOT NULL,
    active                          BOOLEAN,
    cache_status                    TEXT,
    cache_used                      BIGINT,
    cache_free                      BIGINT,
    cache_limit                     BIGINT,
    total_bytes_returned_to_clients BIGINT,
    payload                         JSONB NOT NULL
)""")


def downgrade() -> None:
    for table in ("uploads", "metrics_peers", "metrics_parents", "metrics_reports"):
        op.execute(f"DROP TABLE {table}")
