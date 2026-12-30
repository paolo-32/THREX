"""Source registration and artifact storage (ingestion-contract.md sections 2 and 14).

Nothing here commits: the caller owns the transaction (architecture.md section 6).
Permission checks belong to the API endpoints.
"""

import hashlib
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, InvalidInput
from threx.identity.models import Actor
from threx.sources.models import Artifact, Source
from threx.sources.storage import ArtifactStorage

_UNIQUE_VIOLATION = "23505"


def register_source(
    session: Session,
    name: str,
    source_type: str,
    actor: Actor,
    configuration: dict[str, Any] | None = None,
) -> Source:
    """Register a new source. Names are unique.

    Any non-empty `source_type` is accepted; ingestion rejects unsupported ones.
    """
    if not name.strip():
        raise InvalidInput("source name is empty")
    if not source_type.strip():
        raise InvalidInput("source type is empty")

    source = Source(
        name=name,
        source_type=source_type,
        configuration={} if configuration is None else configuration,
        created_by=actor.id,
    )
    try:
        # A savepoint keeps the caller's transaction usable if the insert fails.
        with session.begin_nested():
            session.add(source)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
            raise
        raise Conflict("a source with this name already exists") from exc
    return source


def _find_artifact(session: Session, source: Source, sha256: str) -> Artifact | None:
    query = select(Artifact).where(Artifact.source_id == source.id, Artifact.sha256 == sha256)
    return session.scalars(query).one_or_none()


def store_artifact(
    session: Session,
    storage: ArtifactStorage,
    source: Source,
    filename: str,
    media_type: str,
    content: bytes,
    actor: Actor,
) -> Artifact:
    """Store a file for a source and return its artifact.

    The same bytes for the same source return the existing artifact unchanged,
    even if the filename or media type differ this time.
    """
    sha256 = hashlib.sha256(content).hexdigest()
    # File first, row second: a rollback may leave an unused file, never a row
    # that points to nothing.
    storage_uri = storage.save(sha256, content)

    existing = _find_artifact(session, source, sha256)
    if existing is not None:
        return existing

    artifact = Artifact(
        source_id=source.id,
        filename=filename,
        media_type=media_type,
        size_bytes=len(content),
        sha256=sha256,
        storage_uri=storage_uri,
        created_by=actor.id,
    )
    try:
        with session.begin_nested():
            session.add(artifact)
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
            raise
        # Another transaction stored the same bytes in the meantime.
        winner = _find_artifact(session, source, sha256)
        if winner is None:
            raise
        return winner
    return artifact


def set_extraction_status(
    session: Session, artifact: Artifact, status: Literal["done", "failed"]
) -> Artifact:
    """Record whether the file could be parsed (ingestion-contract.md section 2).

    The latest parse decides, so a file that failed once can become `done`, for example
    after its mapping was fixed. The database lets only this column of an artifact change.
    """
    if status not in ("done", "failed"):
        raise InvalidInput("extraction status must be done or failed")
    if artifact.extraction_status != status:
        artifact.extraction_status = status
        session.flush()
    return artifact
