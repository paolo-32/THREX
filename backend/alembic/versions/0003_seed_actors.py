"""Seed the MVP actors (ADR-012, ADR-017).

`system` writes imports; `local` is the everyday analyst; `admin` is for the rare
admin-only operations (select it with THREX_LOCAL_ACTOR=admin).

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO actor (name, kind, role) VALUES "
        "('system', 'system', 'analyst'), "
        "('local', 'user', 'analyst'), "
        "('admin', 'user', 'admin')"
    )


def downgrade() -> None:
    # Fails on the foreign keys if one of these actors has already written data:
    # an actor that wrote data cannot be un-seeded.
    op.execute("DELETE FROM actor WHERE name IN ('system', 'local', 'admin')")
