"""Prevent hard deletion from silently breaking saved task intervals."""

from alembic import op

revision: str = "0013_protect_schedule_history"
down_revision: str = "0012_merge_oauth_profile"
branch_labels = None
depends_on = None


def _replace(ondelete: str) -> None:
    op.drop_constraint("fk_schedule_slots_task_id_tasks", "schedule_slots", type_="foreignkey")
    op.create_foreign_key(
        "fk_schedule_slots_task_id_tasks",
        "schedule_slots",
        "tasks",
        ["task_id"],
        ["id"],
        ondelete=ondelete,
        deferrable=True if ondelete == "NO ACTION" else None,
        initially="DEFERRED" if ondelete == "NO ACTION" else None,
    )


def upgrade() -> None:
    _replace("NO ACTION")


def downgrade() -> None:
    _replace("SET NULL")
