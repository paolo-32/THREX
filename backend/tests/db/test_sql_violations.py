"""Run the SQL violation-test files against a database migrated to their revision.

Each file must report zero failures and at least its known number of checks, so a
file that silently stops running checks fails here too.
"""

from pathlib import Path

import pytest
from sqlalchemy.engine import URL

from support import migrate, run_sql_test_file

HERE = Path(__file__).parent

CASES = [
    # (file, revision it targets, known number of checks)
    ("001_baseline_tests.sql", "0001", 170),
    ("002_sighting_tests.sql", "0002", 19),
]


@pytest.mark.db
@pytest.mark.parametrize(("filename", "revision", "min_checks"), CASES)
def test_sql_violation_file(scratch_db: URL, filename: str, revision: str, min_checks: int):
    migrate(scratch_db, revision)
    result = run_sql_test_file(scratch_db, HERE / filename)

    assert result.returncode == 0, result.output
    assert result.failed == 0, result.output
    assert result.passed is not None, result.output
    assert result.passed >= min_checks, result.output
