"""Protect post and LinkedIn connection ownership.

Revision ID: 0002_connection_ownership
Revises: 0001_baseline
Create Date: 2026-12-06

"""
from alembic import op
import sqlalchemy as sa


revision = "0002_connection_ownership"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    inconsistent_post = connection.execute(
        sa.text(
            """
            SELECT 1
            FROM linkedin_posts AS post
            LEFT JOIN linkedin_connections AS linked
                ON linked.id = post.connection_id
            WHERE post.connection_id IS NOT NULL
              AND (
                    linked.id IS NULL
                    OR linked.user_id <> post.user_id
              )
            LIMIT 1
            """
        )
    ).first()
    if inconsistent_post:
        raise RuntimeError(
            "Cannot install LinkedIn ownership guards: existing posts refer "
            "to missing or differently owned connections. Repair the data "
            "before retrying the migration."
        )

    op.execute(
        """
        CREATE TRIGGER linkedin_posts_connection_owner_insert
        BEFORE INSERT ON linkedin_posts
        WHEN NEW.connection_id IS NOT NULL
         AND NOT EXISTS (
            SELECT 1
            FROM linkedin_connections
            WHERE id = NEW.connection_id
              AND user_id = NEW.user_id
         )
        BEGIN
            SELECT RAISE(
                ABORT,
                'post connection must belong to the post user'
            );
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER linkedin_posts_connection_owner_update
        BEFORE UPDATE OF connection_id, user_id ON linkedin_posts
        WHEN NEW.connection_id IS NOT NULL
         AND NOT EXISTS (
            SELECT 1
            FROM linkedin_connections
            WHERE id = NEW.connection_id
              AND user_id = NEW.user_id
         )
        BEGIN
            SELECT RAISE(
                ABORT,
                'post connection must belong to the post user'
            );
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER linkedin_connections_owner_update
        BEFORE UPDATE OF user_id ON linkedin_connections
        WHEN EXISTS (
            SELECT 1
            FROM linkedin_posts
            WHERE connection_id = OLD.id
              AND user_id <> NEW.user_id
        )
        BEGIN
            SELECT RAISE(
                ABORT,
                'connection owner conflicts with post history'
            );
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER linkedin_connections_preserve_post_history
        BEFORE DELETE ON linkedin_connections
        BEGIN
            UPDATE linkedin_posts
            SET connection_id = NULL
            WHERE connection_id = OLD.id;
        END
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER linkedin_connections_preserve_post_history")
    op.execute("DROP TRIGGER linkedin_connections_owner_update")
    op.execute("DROP TRIGGER linkedin_posts_connection_owner_update")
    op.execute("DROP TRIGGER linkedin_posts_connection_owner_insert")
