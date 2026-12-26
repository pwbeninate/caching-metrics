"""Let retention clear old reports' payload.

The daily retention job (app/jobs.py) sets metrics_reports.payload to NULL once a report is older than
RETENTION_PAYLOAD_DAYS. Its columns and child rows stay, so the charts are unchanged; only the original
JSON goes. Backward compatible: the previous code always writes a payload.

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE metrics_reports ALTER COLUMN payload DROP NOT NULL")
    # Retention finds old rows by when they arrived (metrics_reports has metrics_received already).
    op.execute("CREATE INDEX uploads_received ON uploads (received_at)")


def downgrade() -> None:
    op.execute("DROP INDEX uploads_received")
    op.execute("UPDATE metrics_reports SET payload = '{}'::jsonb WHERE payload IS NULL")
    op.execute("ALTER TABLE metrics_reports ALTER COLUMN payload SET NOT NULL")
