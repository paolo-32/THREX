"""The Python locator rules and `threx_valid_locator` in the database must agree."""

import json
from collections.abc import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from locator_cases import CASES
from threx.core.errors import InvalidInput
from threx.evidence.locators import validate_locator
from threx.persistence.db import get_session_factory

pytestmark = pytest.mark.db

# JSON cannot carry these, so the database never sees them.
JSON_CASES = [case for case in CASES if not (isinstance(case[0], dict) and 1 in case[0])]


@pytest.fixture
def session(app_db: URL) -> Iterator[Session]:
    with get_session_factory()() as db_session:
        yield db_session


@pytest.mark.parametrize(("locator", "valid"), JSON_CASES, ids=[str(c[0]) for c in JSON_CASES])
def test_python_and_database_agree(session: Session, locator: object, valid: bool):
    in_database = session.execute(
        text("SELECT threx_valid_locator(CAST(:locator AS jsonb))"),
        {"locator": json.dumps(locator)},
    ).scalar_one()

    try:
        validate_locator(locator)  # type: ignore[arg-type]
        in_python = True
    except InvalidInput:
        in_python = False

    assert in_python == in_database == valid
