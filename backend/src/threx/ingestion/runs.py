"""Ingestion runs: start, finish, and close the stale ones (ingestion-contract.md sections 10, 11).

Nothing here commits: the caller owns the transaction (architecture.md section 6).
"""

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, InvalidInput, NotFound
from threx.identity.models import Actor
from threx.ingestion.models import IngestionRun

RunStatus = Literal["succeeded", "partial", "failed"]
FailureCode = Literal[
    "wrong_cell_count",
    "empty_external_id",
    "duplicate_external_id",
    "bad_event_time",
    "mapping_error",
    "integrity",
    "write_failed",
]

MAX_FAILURES: Final = 100
# OQ-025: a run still `running` after this long is presumed dead.
STALE_AFTER: Final = timedelta(hours=1)

_FOREIGN_KEY_VIOLATION = "23503"


@dataclass(slots=True)
class RunStats:
    """What a run reports when it closes (section 10).

    The caller counts `rows`, `created`, `versioned` and `unchanged`. `add_failure` counts
    `failed` and keeps the first `MAX_FAILURES` failures. `note` says why a whole file or
    run failed; it is not part of the shape in section 10 and is written only when set.
    """

    rows: int = 0
    created: int = 0
    versioned: int = 0
    unchanged: int = 0
    failed: int = 0
    matches_proposed: int = 0
    entities_created: int = 0
    failures: list[dict[str, Any]] = field(default_factory=list)
    failures_truncated: bool = False
    note: str | None = None

    @property
    def succeeded_rows(self) -> int:
        """Rows that were read and handled: new, changed or unchanged."""
        return self.created + self.versioned + self.unchanged

    def add_failure(
        self, row: int, external_id: str | None, code: FailureCode, message: str
    ) -> None:
        self.failed += 1
        if len(self.failures) < MAX_FAILURES:
            self.failures.append(
                {"row": row, "external_id": external_id, "code": code, "message": message}
            )
        else:
            self.failures_truncated = True

    def as_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "rows": self.rows,
            "created": self.created,
            "versioned": self.versioned,
            "unchanged": self.unchanged,
            "failed": self.failed,
            "matches_proposed": self.matches_proposed,
            "entities_created": self.entities_created,
            "failures": list(self.failures),
        }
        if self.failures_truncated:
            data["failures_truncated"] = True
        if self.note is not None:
            data["note"] = self.note
        return data


def run_status(stats: RunStats, *, file_failed: bool = False) -> RunStatus:
    """The closing status of a run (section 10)."""
    if file_failed:
        return "failed"
    if stats.failed == 0:
        return "succeeded"  # includes a header-only file: no rows, no failures
    if stats.succeeded_rows > 0:
        return "partial"
    return "failed"  # every row failed


def _get_running(session: Session, run_id: UUID) -> IngestionRun:
    run = session.get(IngestionRun, run_id)
    if run is None:
        raise NotFound("ingestion run not found")
    # The database does not stop a closed run from being reopened, so this does.
    if run.status != "running":
        raise Conflict("this run is already closed")
    return run


def start_run(session: Session, source_id: UUID, actor: Actor) -> IngestionRun:
    """Open a run for a source. The caller commits it, so a crash leaves it `running`."""
    run = IngestionRun(source_id=source_id, started_by=actor.id)
    try:
        with session.begin_nested():
            session.add(run)
            session.flush()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) == _FOREIGN_KEY_VIOLATION:
            raise NotFound("source or actor not found") from exc
        raise
    return run


def finish_run(
    session: Session, run_id: UUID, stats: RunStats, *, file_failed: bool = False
) -> IngestionRun:
    """Close a running run with its status and statistics."""
    run = _get_running(session, run_id)
    run.status = run_status(stats, file_failed=file_failed)
    run.stats = stats.as_json()
    run.finished_at = func.now()
    session.flush()
    return run


def close_stale_runs(session: Session, older_than: timedelta = STALE_AFTER) -> list[UUID]:
    """Mark `running` runs started more than `older_than` ago as `failed`, with a note.

    Admin operation (OQ-025): nothing calls it in the background. Runs that are already
    closed are never touched. Returns the ids of the runs it closed.
    """
    if older_than <= timedelta(0):
        raise InvalidInput("older_than must be positive")
    stale = session.scalars(
        select(IngestionRun)
        .where(
            IngestionRun.status == "running",
            IngestionRun.started_at < func.now() - older_than,
        )
        .order_by(IngestionRun.started_at, IngestionRun.id)
    ).all()
    for run in stale:
        run.status = "failed"
        run.stats = {**run.stats, "note": f"closed as stale: still running after {older_than}"}
        run.finished_at = func.now()
    session.flush()
    return [run.id for run in stale]
