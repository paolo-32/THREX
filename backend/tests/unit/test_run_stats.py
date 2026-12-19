"""Run statistics and the closing status of a run (ingestion-contract.md section 10)."""

import pytest

from threx.ingestion.runs import MAX_FAILURES, RunStats, run_status


def _stats(created=0, versioned=0, unchanged=0, failed=0) -> RunStats:
    stats = RunStats(rows=created + versioned + unchanged + failed)
    stats.created, stats.versioned, stats.unchanged = created, versioned, unchanged
    stats.failed = failed
    return stats


@pytest.mark.parametrize(
    ("stats", "file_failed", "expected"),
    [
        (_stats(created=3), False, "succeeded"),
        (_stats(unchanged=3), False, "succeeded"),
        (_stats(), False, "succeeded"),  # a header-only file: no rows, no failures
        (_stats(created=2, failed=1), False, "partial"),
        (_stats(versioned=1, failed=1), False, "partial"),
        (_stats(unchanged=1, failed=1), False, "partial"),
        (_stats(failed=3), False, "failed"),  # every row failed
        (_stats(), True, "failed"),  # a file-level failure
        (_stats(created=3), True, "failed"),
    ],
)
def test_the_status_follows_the_rows_and_the_file(stats, file_failed, expected):
    assert run_status(stats, file_failed=file_failed) == expected


def test_a_failure_is_counted_and_listed():
    stats = RunStats()
    stats.add_failure(4, "AIG-1", "wrong_cell_count", "expected 6 cells, found 5")
    assert stats.failed == 1
    assert stats.failures == [
        {
            "row": 4,
            "external_id": "AIG-1",
            "code": "wrong_cell_count",
            "message": "expected 6 cells, found 5",
        }
    ]
    assert "failures_truncated" not in stats.as_json()


def test_failures_are_capped_but_all_are_counted():
    stats = RunStats()
    for row in range(1, MAX_FAILURES + 2):
        stats.add_failure(row, None, "empty_external_id", "empty id")
    data = stats.as_json()
    assert (stats.failed, len(data["failures"]), data["failures_truncated"]) == (
        MAX_FAILURES + 1,
        MAX_FAILURES,
        True,
    )
    assert data["failures"][-1]["row"] == MAX_FAILURES  # the first ones are kept


def test_exactly_the_cap_is_not_truncated():
    stats = RunStats()
    for row in range(1, MAX_FAILURES + 1):
        stats.add_failure(row, None, "empty_external_id", "empty id")
    assert "failures_truncated" not in stats.as_json()


def test_the_json_has_the_documented_keys_and_a_note_only_when_set():
    data = RunStats(rows=2, created=2).as_json()
    assert data == {
        "rows": 2,
        "created": 2,
        "versioned": 0,
        "unchanged": 0,
        "failed": 0,
        "matches_proposed": 0,
        "entities_created": 0,
        "failures": [],
    }
    assert RunStats(note="duplicate header: name").as_json()["note"] == "duplicate header: name"
