"""Store calendar connections and normalized external event occurrences."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014_calendar_storage"
down_revision: str = "0013_protect_schedule_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "calendar_connections",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()")),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("account_id", sa.Text(), nullable=False),
        sa.Column("encrypted_credentials", sa.LargeBinary(), nullable=False),
        sa.Column("needs_reconnect", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_imported_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", "provider"),
        sa.CheckConstraint("provider IN ('google', 'yandex')", name="provider"),
        sa.CheckConstraint("length(account_id) > 0", name="account_id_not_empty"),
    )
    op.create_table(
        "imported_calendar_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()")),
        sa.Column("connection_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("calendar_id", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("occurrence_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("is_busy", sa.Boolean(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["connection_id"], ["calendar_connections.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "connection_id",
            "calendar_id",
            "event_id",
            "occurrence_id",
            name="uq_imported_calendar_events_source",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint(
            "length(calendar_id) > 0 AND length(event_id) > 0 "
            "AND (occurrence_id IS NULL OR length(occurrence_id) > 0)",
            name="source_ids_not_empty",
        ),
        sa.CheckConstraint(
            "(start_at IS NOT NULL AND end_at IS NOT NULL AND end_at > start_at "
            "AND start_date IS NULL AND end_date IS NULL) OR "
            "(start_date IS NOT NULL AND end_date IS NOT NULL AND end_date > start_date "
            "AND start_at IS NULL AND end_at IS NULL)",
            name="interval",
        ),
    )
    op.create_index(
        "ix_imported_calendar_events_connection_start_at",
        "imported_calendar_events",
        ["connection_id", "start_at"],
        postgresql_where=sa.text("start_at IS NOT NULL"),
    )
    op.create_index(
        "ix_imported_calendar_events_connection_start_date",
        "imported_calendar_events",
        ["connection_id", "start_date"],
        postgresql_where=sa.text("start_date IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_table("imported_calendar_events")
    op.drop_table("calendar_connections")
