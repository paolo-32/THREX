import os
from collections.abc import Iterator
from functools import cache

import pytest
from sqlalchemy.engine import URL

from support import migrate, scratch_database, unreachable_reason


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
