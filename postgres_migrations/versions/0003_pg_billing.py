"""Add commercial subscriptions, event receipts, and publishing usage."""

from alembic import context, op
from stage8_schema import migration_tables, require_safe_downgrade

revision = "0003_pg_billing"
down_revision = "0002_pg_remote_mcp"
branch_labels = None
depends_on = None


def upgrade():
    for table in migration_tables():
        table.create(op.get_bind())


def downgrade():
    require_safe_downgrade(context, op.get_bind())
    for table in reversed(migration_tables()):
        table.drop(op.get_bind())
