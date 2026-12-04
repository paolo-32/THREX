"""Baseline schema: runs sql/001_baseline.sql unchanged.

Revision ID: 0001
Revises:
"""

from pathlib import Path

from alembic import op

from threx.persistence.migrations import execute_sql_file

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parents[1] / "sql" / "001_baseline.sql"


def upgrade() -> None:
    execute_sql_file(op.get_bind(), SQL_FILE)


def downgrade() -> None:
    raise RuntimeError("The baseline is not reversible: drop and recreate the database.")
