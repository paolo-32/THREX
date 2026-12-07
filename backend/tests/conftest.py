import os
from collections.abc import Iterator
from functools import cache

import pytest
from sqlalchemy.engine import URL

from support import migrate, scratch_database, unreachable_reason
from threx.core.config import get_settings
from threx.persistence.db import get_engine, get_session_factory


@cache
def _db_unreachable() -> str | None:
    return unreachable_reason()


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Tests marked `db` skip when PostgreSQL is unreachable, or fail if it is required."""
    if item.get_closest_marker("db") is None:
        return
    reason = _db_unreachable()
    if reason is None:
        return
    if os.environ.get("THREX_REQUIRE_DB") == "1":
        pytest.fail(f"THREX_REQUIRE_DB=1 but {reason}", pytrace=False)
    pytest.skip(reason)


@pytest.fixture
def scratch_db() -> Iterator[URL]:
    """An empty scratch database, dropped after the test."""
    with scratch_database() as url:
        yield url


@pytest.fixture
def migrated_db(scratch_db: URL) -> URL:
    """A scratch database migrated to head."""
    migrate(scratch_db)
    return scratch_db


def _clear_app_caches() -> None:
    for cached in (get_settings, get_engine, get_session_factory):
        cached.cache_clear()


@pytest.fixture
def app_db(migrated_db: URL, monkeypatch: pytest.MonkeyPatch) -> Iterator[URL]:
    """Point the application settings at the migrated scratch database."""
    monkeypatch.setenv("THREX_DATABASE_URL", migrated_db.render_as_string(hide_password=False))
    _clear_app_caches()
    yield migrated_db
    get_engine().dispose()
    _clear_app_caches()
