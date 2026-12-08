"""Add one-time scheduled publishing to LinkedIn posts."""

from alembic import op
import sqlalchemy as sa


revision = "0004_scheduled_publishing"
down_revision = "0003_publish_submissions"
branch_labels = None
depends_on = None

COLUMNS = (
    sa.Column("scheduled_at", sa.Integer()),
    sa.Column("next_attempt_at", sa.Integer()),
    sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    sa.Column("updated_at", sa.Integer()),
    sa.Column("schedule_timezone", sa.Text()),
    sa.Column("schedule_request_hash", sa.Text()),
    sa.Column("claim_id", sa.Text()),
    sa.Column("claim_expires_at", sa.Integer()),
)
INDEXES = {
    "ix_linkedin_posts_due": ["status", "next_attempt_at", "id"],
    "ix_linkedin_posts_schedule_lease": ["status", "claim_expires_at"],
    "ix_linkedin_posts_user_schedule": ["user_id", "status", "scheduled_at", "id"],
}


def _begin_sqlite_ddl():
    connection = op.get_bind()
    if not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    return connection


def upgrade():
    if not op.get_context().as_sql:
        _begin_sqlite_ddl()
    for column in COLUMNS:
        op.add_column("linkedin_posts", column)
    for name, columns in INDEXES.items():
        op.create_index(
            name, "linkedin_posts", columns, sqlite_where=sa.text("scheduled_at IS NOT NULL")
        )


def downgrade():
    if op.get_context().as_sql:
        raise RuntimeError("Scheduling downgrade requires an online database safety check.")
    connection = _begin_sqlite_ddl()
    if connection.execute(sa.text(
        "SELECT 1 FROM linkedin_posts WHERE scheduled_at IS NOT NULL LIMIT 1"
    )).first():
        raise RuntimeError("Cannot downgrade while scheduled publishing history exists.")
    for name in INDEXES:
        op.drop_index(name, table_name="linkedin_posts")
    for column in reversed(COLUMNS):
        op.drop_column("linkedin_posts", column.name)
