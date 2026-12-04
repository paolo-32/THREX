from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL

from threx.core.config import get_settings
from threx.persistence.db import get_engine, get_session, get_session_factory


def _clear_caches() -> None:
    for cached in (get_settings, get_engine, get_session_factory):
        cached.cache_clear()


@pytest.fixture
def app_db(migrated_db: URL, monkeypatch: pytest.MonkeyPatch) -> Iterator[URL]:
    """Point the application settings at the scratch database."""
    monkeypatch.setenv("THREX_DATABASE_URL", migrated_db.render_as_string(hide_password=False))
    _clear_caches()
    yield migrated_db
    get_engine().dispose()
    _clear_caches()


@pytest.mark.db
def test_session_connects_to_configured_database(app_db: URL):
    session = next(get_session())
    try:
        assert session.execute(text("SELECT current_database()")).scalar() == app_db.database
    finally:
        session.close()


@pytest.mark.db
def test_session_dependency_never_commits(app_db: URL):
    sessions = get_session()
    session = next(sessions)
    session.execute(
        text("INSERT INTO entity_type (name, description) VALUES ('probe', 'test only')")
    )
    sessions.close()  # end of request without an explicit commit

    with get_engine().connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM entity_type WHERE name = 'probe'"))
        assert count.scalar() == 0
