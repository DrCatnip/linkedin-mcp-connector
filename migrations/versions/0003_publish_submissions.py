"""Persist immediate publishing submissions.

Revision ID: 0003_publish_submissions
Revises: 0002_connection_ownership
"""

from alembic import op
import sqlalchemy as sa


revision = "0003_publish_submissions"
down_revision = "0002_connection_ownership"
branch_labels = None
depends_on = None


def _begin_sqlite_ddl() -> None:
    # Python's legacy SQLite transaction mode does not start a transaction for DDL.
    if op.get_context().as_sql:
        return
    connection = op.get_bind()
    if not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")


def upgrade() -> None:
    _begin_sqlite_ddl()
    op.add_column("linkedin_posts", sa.Column("submission_id", sa.Text()))
    op.add_column("linkedin_posts", sa.Column("submission_connection_id", sa.Integer()))
    op.create_index(
        "uq_linkedin_posts_user_submission",
        "linkedin_posts",
        ["user_id", "submission_id"],
        unique=True,
    )


def downgrade() -> None:
    _begin_sqlite_ddl()
    op.drop_index("uq_linkedin_posts_user_submission", table_name="linkedin_posts")
    op.drop_column("linkedin_posts", "submission_connection_id")
    op.drop_column("linkedin_posts", "submission_id")
