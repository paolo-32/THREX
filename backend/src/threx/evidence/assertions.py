"""Assertions: creation, status changes, supersession and claims (domain-model.md 3.5, 5).

Every creation and every status change writes an event row in the same transaction,
and the database checks the pair at commit. Nothing here commits: the caller owns the
transaction (architecture.md section 6).
"""

import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

from sqlalchemy import Text, Uuid, column, literal, select, table
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, DomainError, Forbidden, InvalidInput, NotFound
from threx.evidence.claims import NewAssertion, validate
from threx.evidence.links import link_evidence
from threx.evidence.models import Assertion, AssertionEvent, AssertionEvidence
from threx.evidence.predicates import get_predicate
from threx.identity.models import Actor

log = logging.getLogger(__name__)

_FOREIGN_KEY_VIOLATION = "23503"
# Live assertions can still be corroborated; rejected and superseded ones cannot.
_LIVE = ("proposed", "accepted", "disputed")
_AI_ORIGINS = ("ai_service", "automated_inference")

# domain-model.md section 5. `superseded` is reached only through supersession.
_TRANSITIONS = {
    ("proposed", "accepted"),
    ("proposed", "rejected"),
    ("proposed", "superseded"),
    ("accepted", "disputed"),
    ("accepted", "superseded"),
    ("disputed", "accepted"),
    ("disputed", "rejected"),
    ("disputed", "superseded"),
    ("rejected", "proposed"),
}

_CONFLICTS = table(
    "assertion_conflict",
    column("assertion_a", Uuid),
    column("assertion_b", Uuid),
    column("subject_entity_id", Uuid),
    column("predicate", Text),
)


@dataclass(frozen=True, slots=True)
class UpsertedClaim:
    outcome: Literal["created", "corroborated"]
    assertion: Assertion


@dataclass(frozen=True, slots=True)
class AssertionConflict:
    """Two accepted assertions on a single-valued predicate that disagree."""

    assertion_a: UUID
    assertion_b: UUID
    subject_entity_id: UUID  # the survivor, after merge resolution
    predicate: str


@contextmanager
def _database_guards(session: Session, error: type[DomainError]) -> Iterator[None]:
    """A savepoint that turns a database rule violation into a domain error.

    The database message goes to the server log, not to the caller.
    """
    try:
        with session.begin_nested():
            yield
    except IntegrityError as exc:
        state = getattr(exc.orig, "sqlstate", None)
        if state == _FOREIGN_KEY_VIOLATION:
            raise NotFound("entity or actor not found") from exc
        if state in ("23000", "23514"):
            log.warning("assertion write refused by the database: %s", exc.orig)
            raise error from exc
        raise


def _get(session: Session, assertion_id: UUID) -> Assertion:
    assertion = session.get(Assertion, assertion_id)
    if assertion is None:
        raise NotFound("assertion not found")
    return assertion


def _insert(
    session: Session,
    new: NewAssertion,
    confidence: object,
    value_type: str | None,
    actor: Actor,
    supersedes_id: UUID | None = None,
) -> Assertion:
    assertion = Assertion(
        subject_entity_id=new.subject_entity_id,
        predicate=new.predicate,
        object_entity_id=new.object_entity_id,
        object_value=new.object_value,
        value_type=value_type,
        valid_from=new.valid_from,
        valid_to=new.valid_to,
        valid_precision=new.valid_precision,
        confidence=confidence,
        status=new.status,
        supersedes_id=supersedes_id,
        origin_type=new.origin_type,
        created_by=actor.id,
        method=new.method,
    )
    with _database_guards(session, InvalidInput):
        session.add(assertion)
        session.flush()
        session.add(
            AssertionEvent(
                assertion_id=assertion.id,
                from_status=None,
                to_status=new.status,
                actor_id=actor.id,
            )
        )
    return assertion


def _move(session: Session, assertion: Assertion, to_status: str, actor: Actor, reason: str):
    from_status = assertion.status
    with _database_guards(session, Conflict):
        assertion.status = to_status
        session.flush()
        session.add(
            AssertionEvent(
                assertion_id=assertion.id,
                from_status=from_status,
                to_status=to_status,
                actor_id=actor.id,
                reason=reason,
            )
        )


def create_assertion(session: Session, new: NewAssertion, actor: Actor) -> Assertion:
    """Create an assertion and its first event."""
    confidence, value_type = validate(new, get_predicate(session, new.predicate))
    return _insert(session, new, confidence, value_type, actor)


def change_status(
    session: Session, assertion_id: UUID, to_status: str, actor: Actor, reason: str
) -> Assertion:
    """Move an assertion to another status, with a reason, writing the event."""
    if to_status == "superseded":
        raise InvalidInput("use supersede_assertion to supersede")
    if not reason.strip():
        raise InvalidInput("a reason is required")
    assertion = _get(session, assertion_id)
    if (assertion.status, to_status) not in _TRANSITIONS:
        raise Conflict(f"an assertion cannot move from {assertion.status} to {to_status}")
    if to_status == "accepted" and assertion.origin_type in _AI_ORIGINS and actor.kind != "user":
        raise Forbidden()
    _move(session, assertion, to_status, actor, reason)
    return assertion


def supersede_assertion(
    session: Session, assertion_id: UUID, new: NewAssertion, actor: Actor, reason: str
) -> Assertion:
    """Correct an assertion: create the replacement and mark the old one superseded."""
    if not reason.strip():
        raise InvalidInput("a reason is required")
    old = _get(session, assertion_id)
    if (old.status, "superseded") not in _TRANSITIONS:
        raise Conflict(f"a {old.status} assertion cannot be superseded")
    confidence, value_type = validate(new, get_predicate(session, new.predicate))
    with session.begin_nested():  # all or nothing
        replacement = _insert(session, new, confidence, value_type, actor, supersedes_id=old.id)
        _move(session, old, "superseded", actor, reason)
    return replacement


def _find_live(session: Session, new: NewAssertion) -> Assertion | None:
    """The live assertion with the same identity (OQ-021).

    Identity is subject, predicate, object or value, and the validity bounds.
    The precision is not part of it.
    """
    query = select(Assertion).where(
        Assertion.subject_entity_id == new.subject_entity_id,
        Assertion.predicate == new.predicate,
        Assertion.status.in_(_LIVE),
        Assertion.object_entity_id.is_not_distinct_from(new.object_entity_id),
        Assertion.valid_from.is_not_distinct_from(new.valid_from),
        Assertion.valid_to.is_not_distinct_from(new.valid_to),
    )
    if new.object_value is None:
        query = query.where(Assertion.object_value.is_(None))
    else:
        # Bound explicitly as JSONB: a plain string would be sent as text.
        query = query.where(Assertion.object_value == literal(new.object_value, JSONB))
    return session.scalars(query.order_by(Assertion.recorded_at, Assertion.id).limit(1)).first()


def upsert_claim(
    session: Session, new: NewAssertion, evidence_ids: Sequence[UUID], actor: Actor
) -> UpsertedClaim:
    """Get or create the assertion for a claim, then link evidence that supports it.

    A claim that matches a live assertion only adds evidence: that assertion's
    confidence and status do not change (OQ-021). All or nothing.
    """
    confidence, value_type = validate(new, get_predicate(session, new.predicate))
    with session.begin_nested():
        assertion = _find_live(session, new)
        outcome: Literal["created", "corroborated"] = "corroborated"
        if assertion is None:
            assertion = _insert(session, new, confidence, value_type, actor)
            outcome = "created"
        for evidence_id in evidence_ids:
            link_evidence(
                session,
                assertion_id=assertion.id,
                evidence_id=evidence_id,
                stance="supports",
                actor=actor,
            )
    return UpsertedClaim(outcome, assertion)


def replace_with_bounded_copy(
    session: Session,
    assertion_id: UUID,
    *,
    valid_to: date,
    evidence_ids: Sequence[UUID],
    actor: Actor,
    reason: str,
) -> Assertion:
    """End an open-ended assertion at `valid_to` without editing it.

    The copy keeps the old assertion's confidence, origin and method, carries its active
    evidence links plus `evidence_ids` as support, and supersedes it
    (ingestion-contract.md section 6, `when_changed`). It keeps the old status, except
    that a disputed assertion yields a `proposed` copy, because an assertion cannot be
    created disputed. All or nothing.
    """
    if not reason.strip():
        raise InvalidInput("a reason is required")
    old = _get(session, assertion_id)
    if old.status not in ("proposed", "accepted", "disputed"):
        raise Conflict(f"a {old.status} assertion cannot be bounded")
    if old.valid_to is not None:
        raise Conflict("this assertion already has an end")
    new = NewAssertion(
        subject_entity_id=old.subject_entity_id,
        predicate=old.predicate,
        status="proposed" if old.status == "disputed" else old.status,  # type: ignore[arg-type]
        confidence=old.confidence,
        origin_type=old.origin_type,  # type: ignore[arg-type]
        method=old.method,
        object_entity_id=old.object_entity_id,
        object_value=old.object_value,
        valid_from=old.valid_from,
        valid_to=valid_to,
        valid_precision=old.valid_precision,  # type: ignore[arg-type]
    )
    confidence, value_type = validate(new, get_predicate(session, new.predicate))
    with session.begin_nested():
        copy = _insert(session, new, confidence, value_type, actor, supersedes_id=old.id)
        active_links = session.scalars(
            select(AssertionEvidence)
            .where(
                AssertionEvidence.assertion_id == old.id, AssertionEvidence.withdrawn_at.is_(None)
            )
            .order_by(AssertionEvidence.linked_at, AssertionEvidence.id)
        ).all()
        for link in active_links:
            link_evidence(
                session,
                assertion_id=copy.id,
                evidence_id=link.evidence_id,
                stance=link.stance,
                actor=actor,
                note=link.note,
            )
        for evidence_id in evidence_ids:
            link_evidence(
                session,
                assertion_id=copy.id,
                evidence_id=evidence_id,
                stance="supports",
                actor=actor,
            )
        _move(session, old, "superseded", actor, reason)
    return copy


def find_conflicts(
    session: Session, subject_entity_id: UUID | None = None
) -> list[AssertionConflict]:
    """Accepted assertions that disagree, from the `assertion_conflict` view.

    The view compares subjects after merge resolution, so `subject_entity_id` here
    means the surviving entity. Nothing changes status automatically (OQ-013).
    """
    query = select(_CONFLICTS)
    if subject_entity_id is not None:
        query = query.where(_CONFLICTS.c.subject_entity_id == subject_entity_id)
    rows = session.execute(query.order_by(_CONFLICTS.c.predicate, _CONFLICTS.c.assertion_a))
    return [AssertionConflict(*row) for row in rows]
