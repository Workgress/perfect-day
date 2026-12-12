from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPkMixin


class ImportedEvent(UUIDPkMixin, TimestampMixin, Base):
    __tablename__ = "imported_events"
    __table_args__ = (
        UniqueConstraint("user_id", "source_id", "external_id"),
        CheckConstraint("end_at > start_at", name="interval"),
        CheckConstraint("length(source_id) > 0", name="source_not_empty"),
        CheckConstraint("length(external_id) > 0", name="external_id_not_empty"),
        Index("ix_imported_events_user_id_start_at_end_at", "user_id", "start_at", "end_at"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Opaque calendar identity; external_id identifies one concrete occurrence.
    source_id: Mapped[str]
    external_id: Mapped[str]
    start_at: Mapped[datetime]
    end_at: Mapped[datetime]
    is_busy: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    is_cancelled: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
