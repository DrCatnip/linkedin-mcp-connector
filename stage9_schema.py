"""Frozen additive schema for account security, privacy, and billing operations."""

from sqlalchemy import BigInteger, Column, ForeignKey, Index, Integer, MetaData, Table, Text, select


def define_stage9_tables(metadata):
    number = Integer().with_variant(BigInteger(), "postgresql")

    def user(primary=False):
        return Column("user_id", number, ForeignKey("users.id", ondelete="CASCADE"),
                      primary_key=primary, nullable=False)

    families = Table(
        "mcp_refresh_families", metadata, Column("id", Text, primary_key=True), user(),
        Column("client_id", Text, nullable=False), Column("issuer", Text, nullable=False),
        Column("resource", Text, nullable=False), Column("scope", Text, nullable=False),
        Column("idle_until", number, nullable=False), Column("absolute_until", number, nullable=False),
        Column("revoked_at", number),
    )
    refresh = Table(
        "mcp_refresh_tokens", metadata, Column("token_hash", Text, primary_key=True),
        Column("family_id", Text, ForeignKey("mcp_refresh_families.id", ondelete="CASCADE"), nullable=False),
        Column("used_at", number),
    )
    access = Table(
        "mcp_family_access", metadata,
        Column("token_hash", Text, ForeignKey("mcp_access_tokens.token_hash", ondelete="CASCADE"), primary_key=True),
        Column("family_id", Text, ForeignKey("mcp_refresh_families.id", ondelete="CASCADE"), nullable=False),
    )
    accounts = Table(
        "account_security", metadata, user(primary=True), Column("session_version", number, nullable=False),
    )
    limits = Table(
        "security_rate_limits", metadata, Column("bucket", Text, primary_key=True),
        Column("count", number, nullable=False), Column("expires_at", number, nullable=False),
    )
    ledger = Table(
        "retained_financial_records", metadata, Column("payment_id", Text, primary_key=True),
        Column("provider_subscription", Text), Column("amount_minor", number, nullable=False),
        Column("currency", Text, nullable=False), Column("plan", Text, nullable=False),
        Column("paid_at", number, nullable=False), Column("retain_until", number, nullable=False),
    )
    inbox = Table(
        "payment_event_inbox", metadata, Column("event_id", Text, primary_key=True),
        Column("body_hash", Text, nullable=False, unique=True), Column("event_data", Text),
        Column("checkout_ref", Text),
        Column("state", Text, nullable=False), Column("attempts", number, nullable=False),
        Column("available_at", number, nullable=False), Column("created_at", number, nullable=False),
        Column("lease", Text),
    )
    review = Table(
        "financial_review_events", metadata, Column("event_id", Text, primary_key=True),
        Column("event_type", Text, nullable=False), Column("payment_ref", Text),
        Column("provider_ref", Text), Column("amount_minor", number), Column("currency", Text),
        Column("received_at", number, nullable=False),
    )
    Index("ix_refresh_family_user", families.c.user_id)
    Index("ix_refresh_family_absolute", families.c.absolute_until)
    Index("ix_refresh_token_family", refresh.c.family_id)
    Index("ix_refresh_access_family", access.c.family_id)
    Index("ix_security_rate_expiry", limits.c.expires_at)
    Index("ix_finance_retention", ledger.c.retain_until)
    Index("ix_payment_inbox_due", inbox.c.state, inbox.c.available_at)
    return families, refresh, access, accounts, limits, ledger, inbox, review


def migration_tables():
    metadata = MetaData()
    Table("users", metadata, Column("id", Integer, primary_key=True))
    Table("mcp_access_tokens", metadata, Column("token_hash", Text, primary_key=True))
    return define_stage9_tables(metadata)


def require_empty(bind):
    for table in migration_tables():
        if bind.execute(select(next(iter(table.c))).limit(1)).first() is not None:
            raise RuntimeError("Stage 9 downgrade requires empty security and retention tables. Restore or repair forward.")
