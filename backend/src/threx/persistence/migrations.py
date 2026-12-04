"""Helpers for hand-written Alembic migrations."""

from pathlib import Path

from sqlalchemy import Connection


def execute_sql_file(connection: Connection, path: Path) -> None:
    """Run a SQL file unchanged, as one batch, inside the migration's transaction.

    The text goes straight to the driver with no parameters, so `%` and `:name`
    in the SQL are never treated as placeholders.
    """
    sql = path.read_text(encoding="utf-8")
    with connection.connection.dbapi_connection.cursor() as cursor:
        cursor.execute(sql)
