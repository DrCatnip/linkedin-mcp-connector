"""Frozen table definitions for the Stage 8 additive revisions."""

import os

from sqlalchemy import BigInteger, Column, ForeignKey, Index, Integer, MetaData, Table, Text, UniqueConstraint, text


def define_billing_tables(metadata):
    number = BigInteger().with_variant(Integer(), "sqlite")

    def owner():
        return Column("user_id", number, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)

    subscriptions = Table(
        "billing_subscriptions", metadata, Column("id", Text, primary_key=True), owner(),
        Column("plan", Text, nullable=False), Column("state", Text, nullable=False),
        Column("open_slot", Integer), UniqueConstraint("user_id", "open_slot"),
        Column("provider_plan", Text, nullable=False), Column("provider_id", Text, unique=True),
        Column("customer_id", Text), Column("merchant_id", Text, nullable=False),
        Column("amount_minor", number, nullable=False), Column("currency", Text, nullable=False),
        Column("plan_terms", Text, nullable=False),
        Column("checkout_url", Text), Column("created_at", number, nullable=False),
        Column("paid_until", number, nullable=False), Column("last_event_at", number, nullable=False),
        Column("cancel_requested", Integer, nullable=False),
    )
    charges = Table(
        "billing_payments", metadata, Column("payment_id", Text, primary_key=True),
        Column("subscription_id", Text, ForeignKey("billing_subscriptions.id", ondelete="CASCADE"), nullable=False),
        Column("amount_minor", number, nullable=False), Column("currency", Text, nullable=False),
        Column("received_at", number, nullable=False), Column("period_end", number, nullable=False),
        UniqueConstraint("subscription_id", "period_end"),
    )
    events = Table(
        "billing_webhook_events", metadata, Column("event_id", Text, primary_key=True),
        Column("body_hash", Text, nullable=False), Column("event_type", Text, nullable=False),
        Column("result", Text, nullable=False), Column("received_at", number, nullable=False),
    )
    usage = Table(
        "publishing_usage", metadata,
        Column("post_id", number, ForeignKey("linkedin_posts.id", ondelete="CASCADE"), primary_key=True),
        owner(), Column("period_start", number, nullable=False),
    )
    Index("ix_billing_subscriptions_user", subscriptions.c.user_id, subscriptions.c.created_at)
    Index("ix_billing_payments_subscription", charges.c.subscription_id, charges.c.received_at)
    Index("ix_publishing_usage_period", usage.c.user_id, usage.c.period_start)
    return subscriptions, charges, events, usage


def migration_tables():
    metadata = MetaData()
    for name in ("users", "linkedin_posts"):
        Table(name, metadata, Column("id", Integer, primary_key=True))
    return define_billing_tables(metadata)


def require_safe_downgrade(context, bind):
    if context.is_offline_mode():
        raise RuntimeError("Billing downgrade requires an online safety check.")
    if context.get_x_argument(as_dictionary=True).get("confirm_billing_data_loss") == "yes":
        return
    if os.getenv("APP_ENV", "development").strip().casefold() == "production":
        raise RuntimeError("Production billing downgrade requires explicit confirmation after verifying a backup.")
    for table in migration_tables():
        if bind.execute(text(f"SELECT 1 FROM {table.name} LIMIT 1")).first() is not None:
            raise RuntimeError("Billing downgrade would remove data. Verify an encrypted backup and explicitly confirm billing data loss.")
