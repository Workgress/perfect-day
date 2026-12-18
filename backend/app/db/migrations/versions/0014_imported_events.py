"""Store concrete imported event occurrences for occupancy queries."""

import sqlalchemy as sa
from alembic import op

revision = "0014_imported_events"
down_revision = "0013_protect_schedule_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "imported_events",
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_busy", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("is_cancelled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", "source_id", "external_id"),
        sa.CheckConstraint("end_at > start_at", name="interval"),
        sa.CheckConstraint("length(source_id) > 0", name="source_not_empty"),
        sa.CheckConstraint("length(external_id) > 0", name="external_id_not_empty"),
    )
    op.create_index(
        "ix_imported_events_user_id_start_at_end_at",
        "imported_events",
        ["user_id", "start_at", "end_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_imported_events_user_id_start_at_end_at", table_name="imported_events")
    op.drop_table("imported_events")
