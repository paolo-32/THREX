"""Links between assertions and evidence (domain-model.md section 3.5).

A link is never deleted. A mistaken stance or link is corrected by withdrawing it
and adding a new one. Nothing here commits: the caller owns the transaction.
"""

from collections.abc import Collection
from uuid import UUID

from sqlalchemy import Uuid, column, func, select, table
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, InvalidInput, NotFound
from threx.evidence.models import AssertionEvidence
from threx.identity.models import Actor

_UNIQUE_VIOLATION = "23505"
_FOREIGN_KEY_VIOLATION = "23503"
_INTEGRITY_VIOLATION = "23000"  # raised by the database guards (THREX: ...)
_STANCES = ("supports", "contradicts")

_UNSUBSTANTIATED = table("assertion_unsubstantiated", column("assertion_id", Uuid))


def _find_active(
    session: Session, assertion_id: UUID, evidence_id: UUID
) -> AssertionEvidence | None:
    query = select(AssertionEvidence).where(
        AssertionEvidence.assertion_id == assertion_id,
        AssertionEvidence.evidence_id == evidence_id,
        AssertionEvidence.withdrawn_at.is_(None),
    )
    return session.scalars(query).one_or_none()


def _same_stance_or_conflict(link: AssertionEvidence, stance: str) -> AssertionEvidence:
    if link.stance != stance:
        raise Conflict("an active link with the other stance exists; withdraw it first")
    return link


def link_evidence(
    session: Session,
    *,
    assertion_id: UUID,
    evidence_id: UUID,
    stance: str,
    actor: Actor,
    note: str | None = None,
) -> AssertionEvidence:
    """Link evidence to an assertion with a stance.

    Linking the same pair with the same stance again returns the active link.
    The other stance is a conflict: withdraw the link first, then add the new one.
    """
    if stance not in _STANCES:
        raise InvalidInput("stance must be 'supports' or 'contradicts'")

    existing = _find_active(session, assertion_id, evidence_id)
    if existing is not None:
        return _same_stance_or_conflict(existing, stance)

    link = AssertionEvidence(
        assertion_id=assertion_id,
        evidence_id=evidence_id,
        stance=stance,
        note=note,
        linked_by=actor.id,
    )
    try:
        with session.begin_nested():
            session.add(link)
    except IntegrityError as exc:
        state = getattr(exc.orig, "sqlstate", None)
        if state == _FOREIGN_KEY_VIOLATION:
            raise NotFound("assertion or evidence not found") from exc
        if state != _UNIQUE_VIOLATION:
            raise
        # Another transaction linked the same pair in the meantime.
        winner = _find_active(session, assertion_id, evidence_id)
        if winner is None:
            raise
        return _same_stance_or_conflict(winner, stance)
    return link


def withdraw_link(session: Session, link_id: UUID, actor: Actor, reason: str) -> AssertionEvidence:
    """Withdraw a link, once. The reason is mandatory."""
    if not reason.strip():
        raise InvalidInput("a reason is required")
    link = session.get(AssertionEvidence, link_id)
    if link is None:
        raise NotFound("link not found")
    if link.withdrawn_at is not None:
        raise Conflict("this link is already withdrawn")

    link.withdrawn_at = func.now()
    link.withdrawn_by = actor.id
    link.withdrawn_reason = reason
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != _INTEGRITY_VIOLATION:
            raise
        raise Conflict("this link is already withdrawn") from exc  # lost a race
    session.refresh(link)
    return link


def unsubstantiated_assertions(
    session: Session, assertion_ids: Collection[UUID] | None = None
) -> set[UUID]:
    """Assertions with no active `supports` link, whatever their status.

    Pass `assertion_ids` to check only those; without it, every assertion is checked.
    """
    query = select(_UNSUBSTANTIATED.c.assertion_id)
    if assertion_ids is not None:
        if not assertion_ids:
            return set()
        query = query.where(_UNSUBSTANTIATED.c.assertion_id.in_(assertion_ids))
    return set(session.scalars(query))
