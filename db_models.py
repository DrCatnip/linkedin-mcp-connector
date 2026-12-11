from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    ForeignKey,
    Index,
    Integer,
    Text,
    TIMESTAMP,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from stage7_schema import define_stage7_tables
from stage8_schema import define_billing_tables
from stage9_schema import define_stage9_tables


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
        nullable=True,
    )
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    connections: Mapped[list[LinkedInConnection]] = relationship(
        back_populates="user"
    )
    posts: Mapped[list[LinkedInPost]] = relationship(back_populates="user")


class LinkedInConnection(Base):
    __tablename__ = "linkedin_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "linkedin_sub"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
        nullable=True,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    linkedin_sub: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    linkedin_email: Mapped[str | None] = mapped_column(Text)
    encrypted_access_token: Mapped[str] = mapped_column(Text, nullable=False)
    expires_in: Mapped[int | None] = mapped_column(Integer)
    connected_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP,
        server_default=text("CURRENT_TIMESTAMP"),
    )

    user: Mapped[User] = relationship(back_populates="connections")
    posts: Mapped[list[LinkedInPost]] = relationship(
        back_populates="connection"
    )


class LinkedInPost(Base):
    __tablename__ = "linkedin_posts"
    __table_args__ = (
        Index("uq_linkedin_posts_user_submission", "user_id", "submission_id", unique=True),
        Index("ix_linkedin_posts_due", "status", "next_attempt_at", "id",
              sqlite_where=text("scheduled_at IS NOT NULL")),
        Index("ix_linkedin_posts_schedule_lease", "status", "claim_expires_at",
              sqlite_where=text("scheduled_at IS NOT NULL")),
        Index("ix_linkedin_posts_user_schedule", "user_id", "status", "scheduled_at", "id",
              sqlite_where=text("scheduled_at IS NOT NULL")),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
        nullable=True,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    connection_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("linkedin_connections.id", ondelete="SET NULL"),
    )
    post_text: Mapped[str] = mapped_column(Text, nullable=False)
    submission_id: Mapped[str | None] = mapped_column(Text)
    # Retain the confirmed account ID even when disconnection clears the foreign key.
    submission_connection_id: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    linkedin_post_id: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP,
        server_default=text("CURRENT_TIMESTAMP"),
    )
    published_at: Mapped[datetime | None] = mapped_column(TIMESTAMP)
    scheduled_at: Mapped[int | None] = mapped_column(Integer)
    next_attempt_at: Mapped[int | None] = mapped_column(Integer)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    updated_at: Mapped[int | None] = mapped_column(Integer)
    schedule_timezone: Mapped[str | None] = mapped_column(Text)
    schedule_request_hash: Mapped[str | None] = mapped_column(Text)
    claim_id: Mapped[str | None] = mapped_column(Text)
    claim_expires_at: Mapped[int | None] = mapped_column(Integer)

    user: Mapped[User] = relationship(back_populates="posts")
    connection: Mapped[LinkedInConnection | None] = relationship(
        back_populates="posts"
    )


define_stage7_tables(Base.metadata)
define_billing_tables(Base.metadata)
define_stage9_tables(Base.metadata)
