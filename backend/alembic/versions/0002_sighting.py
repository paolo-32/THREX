"""Sightings and the missing-records view: runs sql/002_sighting.sql unchanged.

Revision ID: 0002
Revises: 0001
"""

from pathlib import Path

from alembic import op

from threx.persistence.migrations import execute_sql_file

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parents[1] / "sql" / "002_sighting.sql"


def upgrade() -> None:
    execute_sql_file(op.get_bind(), SQL_FILE)


def downgrade() -> None:
    # Reverse order of creation; dropping the table drops its triggers.
    op.execute("DROP VIEW record_missing")
    op.execute("DROP TABLE sighting")
    op.execute("DROP FUNCTION threx_sighting_guard()")
