"""Merge the independently applied calendar and occupancy storage revisions."""

revision = "0015_merge_calendar_events"
down_revision = ("0014_calendar_storage", "0014_imported_events")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
