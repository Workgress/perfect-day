from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for name, default in (
        ("short_break_duration_min", "15"),
        ("long_break_duration_min", "30"),
        ("short_break_after_min", "90"),
        ("long_break_after_min", "120"),
        ("intensity_gap_min", "10"),
    ):
        op.add_column(
            "user_profiles",
            sa.Column(name, sa.SmallInteger(), nullable=False, server_default=sa.text(default)),
        )
    op.create_check_constraint(
        "break_durations",
        "user_profiles",
        "short_break_duration_min BETWEEN 1 AND 120 AND "
        "long_break_duration_min BETWEEN 1 AND 120 AND "
        "long_break_duration_min >= short_break_duration_min",
    )
    op.create_check_constraint(
        "break_thresholds",
        "user_profiles",
        "short_break_after_min BETWEEN 5 AND 480 AND "
        "long_break_after_min BETWEEN 5 AND 480 AND "
        "long_break_after_min > short_break_after_min",
    )
    op.create_check_constraint(
        "intensity_gap_range", "user_profiles", "intensity_gap_min BETWEEN 0 AND 60"
    )


def downgrade() -> None:
    for name in ("intensity_gap_range", "break_thresholds", "break_durations"):
        op.drop_constraint(op.f(f"ck_user_profiles_{name}"), "user_profiles", type_="check")
    for name in (
        "intensity_gap_min",
        "long_break_after_min",
        "short_break_after_min",
        "long_break_duration_min",
        "short_break_duration_min",
    ):
        op.drop_column("user_profiles", name)
