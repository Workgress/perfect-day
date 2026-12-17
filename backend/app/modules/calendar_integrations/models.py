import uuid
from datetime import date, datetime
from typing import Literal

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPkMixin

type CalendarProvider = Literal["google", "yandex"]


class CalendarConnection(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "calendar_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "provider"),
        CheckConstraint("provider IN ('google', 'yandex')", name="provider"),
        CheckConstraint("length(account_id) > 0", name="account_id_not_empty"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[CalendarProvider] = mapped_column(String(16))
    account_id: Mapped[str]
    encrypted_credentials: Mapped[bytes] = mapped_column(LargeBinary, deferred_raiseload=True)
    needs_reconnect: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    last_imported_at: Mapped[datetime | None]


class ImportedCalendarEvent(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "imported_calendar_events"
    __table_args__ = (
        UniqueConstraint(
            "connection_id",
            "calendar_id",
            "event_id",
            "occurrence_id",
            name="uq_imported_calendar_events_source",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "length(calendar_id) > 0 AND length(event_id) > 0 "
            "AND (occurrence_id IS NULL OR length(occurrence_id) > 0)",
            name="source_ids_not_empty",
        ),
        CheckConstraint(
            "(start_at IS NOT NULL AND end_at IS NOT NULL AND end_at > start_at "
            "AND start_date IS NULL AND end_date IS NULL) OR "
            "(start_date IS NOT NULL AND end_date IS NOT NULL AND end_date > start_date "
            "AND start_at IS NULL AND end_at IS NULL)",
            name="interval",
        ),
        Index(
            "ix_imported_calendar_events_connection_start_at",
            "connection_id",
            "start_at",
            postgresql_where=text("start_at IS NOT NULL"),
        ),
        Index(
            "ix_imported_calendar_events_connection_start_date",
            "connection_id",
            "start_date",
            postgresql_where=text("start_date IS NOT NULL"),
        ),
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("calendar_connections.id", ondelete="CASCADE")
    )
    connection: Mapped[CalendarConnection] = relationship(lazy="raise")
    calendar_id: Mapped[str]
    event_id: Mapped[str]
    occurrence_id: Mapped[str | None]
    title: Mapped[str]
    is_busy: Mapped[bool]
    start_at: Mapped[datetime | None]
    end_at: Mapped[datetime | None]
    start_date: Mapped[date | None]
    end_date: Mapped[date | None]
