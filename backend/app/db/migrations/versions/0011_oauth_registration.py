"""Allow passwordless OAuth accounts and bind pending email verification to the browser."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_oauth_registration"
down_revision: str | None = "0010_oauth_identities"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("users", "password_hash", existing_type=sa.Text(), nullable=True)
    op.add_column(
        "users", sa.Column("oauth_verification_binding_hash", sa.String(64), nullable=True)
    )


def downgrade() -> None:
    # Refuse a lossy downgrade instead of deleting OAuth users or inventing passwords.
    connection = op.get_bind()
    if connection.scalar(
        sa.text("SELECT EXISTS (SELECT 1 FROM users WHERE password_hash IS NULL)")
    ):
        raise RuntimeError("Cannot downgrade while passwordless users exist")
    op.drop_column("users", "oauth_verification_binding_hash")
    op.alter_column("users", "password_hash", existing_type=sa.Text(), nullable=False)
