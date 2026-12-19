"""Ingestion runs against a real database (ingestion-contract.md sections 10 and 11)."""

from collections.abc import Iterator
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from sqlhelpers import new_source
from threx.core.errors import Conflict, InvalidInput, NotFound
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.ingestion.models import IngestionRun
from threx.ingestion.runs import MAX_FAILURES, RunStats, close_stale_runs, finish_run, start_run
from threx.persistence.db import get_session_factory

pytestmark = pytest.mark.db


@pytest.fixture
def session(app_db: URL) -> Iterator[Session]:
    with get_session_factory()() as db_session:
        yield db_session


@pytest.fixture
def system(session: Session) -> Actor:
    found = get_actor_by_name(session, "system")
    assert found is not None
    return found


@pytest.fixture
def source_id(session: Session) -> UUID:
    return new_source(session, "registry")


def _count_runs(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(IngestionRun))


def _age(session: Session, run_id: UUID, hours: int) -> None:
    """Make a run look as if it started `hours` ago (a test-only write)."""
    session.execute(
        text(
            "UPDATE ingestion_run SET started_at = now() - make_interval(hours => :h) WHERE id = :i"
        ),
        {"h": hours, "i": run_id},
    )
    session.expire_all()


# --- start_run and finish_run --------------------------------------------------


def test_a_run_starts_running_for_its_source_and_actor(
    session: Session, system: Actor, source_id: UUID
):
    run = start_run(session, source_id, system)
    session.commit()
    session.expire_all()

    run = session.get(IngestionRun, run.id)
    assert (run.status, run.finished_at, run.stats) == ("running", None, {})
    assert (run.source_id, run.started_by) == (source_id, system.id)
    assert run.started_at is not None


def test_an_unknown_source_is_not_found_and_the_session_survives(session: Session, system: Actor):
    with pytest.raises(NotFound):
        start_run(session, uuid4(), system)
    assert _count_runs(session) == 0


def test_a_run_finishes_with_its_status_and_statistics(
    session: Session, system: Actor, source_id: UUID
):
    run = start_run(session, source_id, system)
    stats = RunStats(rows=3, created=2, unchanged=1)

    finish_run(session, run.id, stats)
    session.commit()
    session.expire_all()

    run = session.get(IngestionRun, run.id)
    assert run.status == "succeeded"
    assert run.finished_at is not None and run.finished_at >= run.started_at
    assert run.stats == stats.as_json()


@pytest.mark.parametrize(
    ("created", "failed", "file_failed", "expected"),
    [
        (2, 0, False, "succeeded"),
        (2, 1, False, "partial"),
        (0, 2, False, "failed"),
        (2, 0, True, "failed"),
    ],
)
def test_the_stored_status_follows_the_rows_and_the_file(
    session: Session, system: Actor, source_id: UUID, created, failed, file_failed, expected
):
    run = start_run(session, source_id, system)
    stats = RunStats(rows=created + failed, created=created)
    for row in range(failed):
        stats.add_failure(row + 1, None, "empty_external_id", "empty id")

    finish_run(session, run.id, stats, file_failed=file_failed)

    assert session.get(IngestionRun, run.id).status == expected


def test_failures_are_stored_capped_and_a_note_is_kept(
    session: Session, system: Actor, source_id: UUID
):
    run = start_run(session, source_id, system)
    stats = RunStats(rows=MAX_FAILURES + 1, note="every row failed")
    for row in range(1, MAX_FAILURES + 2):
        stats.add_failure(row, f"id-{row}", "duplicate_external_id", "seen before")

    finish_run(session, run.id, stats)
    session.commit()
    session.expire_all()

    stored = session.get(IngestionRun, run.id).stats
    assert stored["failed"] == MAX_FAILURES + 1
    assert len(stored["failures"]) == MAX_FAILURES
    assert stored["failures_truncated"] is True
    assert stored["note"] == "every row failed"
    assert stored["failures"][0] == {
        "row": 1,
        "external_id": "id-1",
        "code": "duplicate_external_id",
        "message": "seen before",
    }


def test_a_closed_run_cannot_be_finished_again(session: Session, system: Actor, source_id: UUID):
    run = start_run(session, source_id, system)
    finish_run(session, run.id, RunStats(rows=1, created=1))

    with pytest.raises(Conflict):
        finish_run(session, run.id, RunStats(rows=1, failed=1), file_failed=True)

    assert session.get(IngestionRun, run.id).status == "succeeded"


def test_an_unknown_run_is_not_found(session: Session):
    with pytest.raises(NotFound):
        finish_run(session, uuid4(), RunStats())


def test_the_service_never_commits(session: Session, system: Actor, source_id: UUID):
    session.commit()
    start_run(session, source_id, system)
    session.rollback()
    assert _count_runs(session) == 0


# --- close_stale_runs ----------------------------------------------------------


def test_only_old_running_runs_are_closed(session: Session, system: Actor, source_id: UUID):
    old = start_run(session, source_id, system)
    recent = start_run(session, source_id, system)
    done = start_run(session, source_id, system)
    finish_run(session, done.id, RunStats(rows=1, created=1))
    _age(session, old.id, hours=2)
    _age(session, done.id, hours=3)

    closed = close_stale_runs(session, timedelta(hours=1))
    session.expire_all()

    assert closed == [old.id]
    stale = session.get(IngestionRun, old.id)
    assert stale.status == "failed" and stale.finished_at is not None
    assert "closed as stale" in stale.stats["note"]
    assert session.get(IngestionRun, recent.id).status == "running"
    assert session.get(IngestionRun, done.id).status == "succeeded"
    assert "note" not in session.get(IngestionRun, done.id).stats


def test_closing_stale_runs_twice_closes_nothing_the_second_time(
    session: Session, system: Actor, source_id: UUID
):
    run = start_run(session, source_id, system)
    _age(session, run.id, hours=2)

    assert close_stale_runs(session) == [run.id]
    assert close_stale_runs(session) == []


def test_the_default_threshold_is_one_hour(session: Session, system: Actor, source_id: UUID):
    fresh = start_run(session, source_id, system)
    stale = start_run(session, source_id, system)
    _age(session, stale.id, hours=2)

    assert close_stale_runs(session) == [stale.id]
    assert session.get(IngestionRun, fresh.id).status == "running"


def test_the_threshold_must_be_positive(session: Session):
    with pytest.raises(InvalidInput):
        close_stale_runs(session, timedelta(0))
