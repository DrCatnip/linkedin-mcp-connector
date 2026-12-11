"""Add refresh-token families, account controls, and operational records."""

from alembic import context, op
from stage9_schema import migration_tables, require_empty

revision = "0004_pg_launch_security"
down_revision = "0003_pg_billing"
branch_labels = None
depends_on = None


def upgrade():
    for table in migration_tables():
        table.create(op.get_bind())


def downgrade():
    if context.is_offline_mode():
        raise RuntimeError("Stage 9 downgrade requires an online safety check.")
    bind = op.get_bind()
    require_empty(bind)
    for table in reversed(migration_tables()):
        table.drop(bind)
