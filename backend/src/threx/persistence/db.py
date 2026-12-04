"""Engine and session management.

The session dependency never commits: the application layer commits explicitly
(architecture.md section 6), so deferred constraint triggers fire inside the request.
"""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from threx.core.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request, rolled back unless committed."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()
