"""Alembic environment.

There is no ORM metadata and no autogenerate: the SQL files in `sql/` are the
authoritative DDL, and every migration is hand-written.
"""

from alembic import context
from sqlalchemy import create_engine, pool

from threx.core.config import get_settings

if context.is_offline_mode():
    raise RuntimeError("Offline (--sql) mode is not supported: migrations execute SQL files.")

url = context.config.get_main_option("sqlalchemy.url") or get_settings().database_url
engine = create_engine(url, poolclass=pool.NullPool)

try:
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=None,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
