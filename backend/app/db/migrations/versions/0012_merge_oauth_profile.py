"""Join the published OAuth and profile-settings histories without changing either."""

from collections.abc import Sequence

revision: str = "0012_merge_oauth_profile"
down_revision: tuple[str, str] = ("0011_oauth_registration", "0010")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
