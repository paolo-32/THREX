"""Recording and reading evidence (domain-model.md section 3.3).

Nothing here commits: the caller owns the transaction (architecture.md section 6).
"""

import hashlib
import logging
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, Forbidden, InvalidInput, NotFound
from threx.evidence.canonical import ensure_storable
from threx.evidence.locators import validate_locator
from threx.evidence.models import Evidence
from threx.identity.models import Actor
from threx.identity.permissions import can_read_evidence

log = logging.getLogger(__name__)

_UNIQUE_VIOLATION = "23505"
_FOREIGN_KEY_VIOLATION = "23503"


def _find(session: Session, observation_id: UUID, locator: dict[str, Any]) -> Evidence | None:
    query = select(Evidence).where(
        Evidence.observation_id == observation_id, Evidence.locator == locator
    )
    return session.scalars(query).one_or_none()


def _same_excerpt_or_conflict(evidence: Evidence, digest: str) -> Evidence:
    if evidence.content_hash != digest:
        # Observations never change, so one location has one excerpt.
        raise Conflict("this location already has a different excerpt")
    return evidence


def record_evidence(
    session: Session,
    *,
    observation_id: UUID,
    locator: Mapping[str, Any],
    excerpt: str,
    actor: Actor,
) -> Evidence:
    """Get or create the evidence for one location of an observation.

    There is one evidence row per `(observation, locator)`, shared by every
    assertion that cites it. The caller supplies the excerpt as it should be
    stored (ingestion-contract.md section 4); its SHA-256 is computed here.
    """
    clean = validate_locator(locator)
    if not excerpt.strip():
        raise InvalidInput("excerpt is empty")
    ensure_storable(excerpt)
    digest = hashlib.sha256(excerpt.encode("utf-8")).hexdigest()

    existing = _find(session, observation_id, clean)
    if existing is not None:
        return _same_excerpt_or_conflict(existing, digest)

    evidence = Evidence(
        observation_id=observation_id,
        locator=clean,
        excerpt=excerpt,
        content_hash=digest,
        created_by=actor.id,
    )
    try:
        # A savepoint keeps the caller's transaction usable if the insert fails.
        with session.begin_nested():
            session.add(evidence)
    except IntegrityError as exc:
        state = getattr(exc.orig, "sqlstate", None)
        if state == _FOREIGN_KEY_VIOLATION:
            raise NotFound("observation not found") from exc
        if state != _UNIQUE_VIOLATION:
            raise
        # Another transaction recorded the same location in the meantime.
        winner = _find(session, observation_id, clean)
        if winner is None:
            raise
        return _same_excerpt_or_conflict(winner, digest)
    return evidence


def read_evidence(session: Session, evidence_id: UUID, actor: Actor) -> Evidence:
    """Return one piece of evidence if the actor may read it (invariant 11)."""
    evidence = session.get(Evidence, evidence_id)
    if evidence is None:
        raise NotFound("evidence not found")
    if not can_read_evidence(actor, evidence):
        log.warning("evidence %s refused for actor %s", evidence_id, actor.name)
        raise Forbidden()
    return evidence
