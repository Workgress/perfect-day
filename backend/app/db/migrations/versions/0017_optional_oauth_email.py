"""Allow provider-only accounts and store proposed addresses on verification tickets."""

import sqlalchemy as sa
from alembic import op

revision = "0017_optional_oauth_email"
down_revision = "0016_vk_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("users", "email", nullable=True)
    op.add_column("email_tokens", sa.Column("pending_email", sa.Text(), nullable=True))


def downgrade() -> None:
    # Let PostgreSQL refuse a downgrade while accounts without email exist.
    op.alter_column("users", "email", nullable=False)
    op.drop_column("email_tokens", "pending_email")
