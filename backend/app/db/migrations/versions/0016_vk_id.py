"""Allow VK ID in the authentication identity table only."""

from alembic import op

revision = "0016_vk_id"
down_revision = "0015_merge_calendar_events"
branch_labels = None
depends_on = None


def _providers(condition: str) -> None:
    name = op.f("ck_external_identities_provider")
    op.drop_constraint(name, "external_identities", type_="check")
    op.create_check_constraint(name, "external_identities", condition)


def upgrade() -> None:
    _providers("provider IN ('google', 'yandex', 'vk')")


def downgrade() -> None:
    # PostgreSQL rejects the downgrade if it would strand existing VK identities.
    _providers("provider IN ('google', 'yandex')")
