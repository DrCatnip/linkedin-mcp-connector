"""Frozen schema definitions for the Stage 7 additive migrations."""

from sqlalchemy import BigInteger, Column, ForeignKey, Index, Integer, Table, Text, UniqueConstraint


def define_stage7_tables(metadata):
    def owner(nullable=False):
        return Column("user_id", Integer().with_variant(BigInteger(), "postgresql"),
                      ForeignKey("users.id", ondelete="CASCADE"), nullable=nullable)

    codes = Table(
        "mcp_oauth_codes", metadata,
        Column("request_id", Text, primary_key=True),
        owner(nullable=True),
        Column("code_hash", Text, unique=True),
        Column("client_id", Text, nullable=False),
        Column("redirect_uri", Text, nullable=False),
        Column("state", Text),
        Column("challenge", Text, nullable=False),
        Column("issuer", Text, nullable=False),
        Column("resource", Text, nullable=False),
        Column("scope", Text, nullable=False),
        Column("expires_at", Integer, nullable=False),
    )
    tokens = Table(
        "mcp_access_tokens", metadata,
        Column("token_hash", Text, primary_key=True),
        owner(),
        Column("client_id", Text, nullable=False),
        Column("issuer", Text, nullable=False),
        Column("resource", Text, nullable=False),
        Column("scope", Text, nullable=False),
        Column("expires_at", Integer, nullable=False),
    )
    actions = Table(
        "mcp_action_approvals", metadata,
        Column("approval_id", Text, primary_key=True),
        owner(),
        Column("submission_id", Text, nullable=False),
        Column("token_hash", Text, nullable=False),
        Column("action", Text, nullable=False),
        Column("payload", Text),
        Column("payload_hash", Text, nullable=False),
        Column("expires_at", Integer, nullable=False),
        Column("consumed_at", Integer),
        UniqueConstraint("user_id", "submission_id"),
    )
    Index("ix_mcp_oauth_codes_expiry", codes.c.expires_at)
    Index("ix_mcp_access_tokens_user_expiry", tokens.c.user_id, tokens.c.expires_at)
    Index("ix_mcp_access_tokens_expiry", tokens.c.expires_at)
    Index("ix_mcp_action_approvals_token", actions.c.token_hash)
    Index("ix_mcp_action_approvals_expiry", actions.c.expires_at)
    Index("ix_mcp_action_approvals_user_expiry", actions.c.user_id, actions.c.expires_at)
    return codes, tokens, actions


def migration_tables():
    from sqlalchemy import MetaData

    metadata = MetaData()
    Table("users", metadata, Column("id", Integer, primary_key=True))
    return define_stage7_tables(metadata)
