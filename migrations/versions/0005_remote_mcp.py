"""Add remote MCP authorization and browser approval persistence."""

from alembic import op
from stage7_schema import migration_tables

revision = "0005_remote_mcp"
down_revision = "0004_scheduled_publishing"
branch_labels = None
depends_on = None


def upgrade():
    for table in migration_tables():
        table.create(op.get_bind())


def downgrade():
    for table in reversed(migration_tables()):
        table.drop(op.get_bind())
