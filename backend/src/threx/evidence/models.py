"""Tables owned by `evidence` (domain-model.md section 3)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, FetchedValue, Numeric, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from threx.persistence.base import Base


class Observation(Base):
    """What a source said. Immutable."""

    __tablename__ = "observation"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    # The ids below belong to other modules; the foreign keys live in the database only.
    source_id: Mapped[UUID]
    external_id: Mapped[str]
    version: Mapped[int]
    supersedes_observation_id: Mapped[UUID | None]
    artifact_id: Mapped[UUID | None]
    extractor: Mapped[str | None]
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    content_hash: Mapped[str]
    source_event_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    ingestion_run_id: Mapped[UUID]


class Evidence(Base):
    """A piece of an observation that supports or contradicts a claim. Immutable."""

    __tablename__ = "evidence"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    observation_id: Mapped[UUID]
    locator: Mapped[dict[str, Any]] = mapped_column(JSONB)
    excerpt: Mapped[str]
    content_hash: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    created_by: Mapped[UUID]


class Predicate(Base):
    """An allowed claim type. Reference data: migrations write it, this module only reads."""

    __tablename__ = "predicate"

    name: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str]
    subject_types: Mapped[list[str]] = mapped_column(ARRAY(Text))
    object_types: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    value_type: Mapped[str | None]
    cardinality: Mapped[str]
    is_identifier: Mapped[bool]
    description: Mapped[str]


class AssertionEvidence(Base):
    """Link between an assertion and a piece of evidence. Withdrawn, never deleted."""

    __tablename__ = "assertion_evidence"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    # Assertions are mapped in the next PR; the foreign key lives in the database.
    assertion_id: Mapped[UUID]
    evidence_id: Mapped[UUID]
    stance: Mapped[str]
    note: Mapped[str | None]
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    linked_by: Mapped[UUID]
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_by: Mapped[UUID | None]
    withdrawn_reason: Mapped[str | None]


class Assertion(Base):
    """A claim about the world. Immutable except `status`."""

    __tablename__ = "assertion"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    # Entity ids belong to `entities`; the foreign keys live in the database only.
    subject_entity_id: Mapped[UUID]
    predicate: Mapped[str]
    object_entity_id: Mapped[UUID | None]
    # None must be stored as SQL NULL ("no literal value"), never as JSON null.
    object_value: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True))
    value_type: Mapped[str | None]
    valid_from: Mapped[date | None]
    valid_to: Mapped[date | None]
    valid_precision: Mapped[str | None]
    # The generated `valid_range` column is not mapped: it is never written by the application.
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    confidence: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    status: Mapped[str]
    supersedes_id: Mapped[UUID | None]
    origin_type: Mapped[str]
    created_by: Mapped[UUID]
    method: Mapped[str]


class AssertionEvent(Base):
    """One status change of an assertion, or its creation (`from_status` is None)."""

    __tablename__ = "assertion_event"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    assertion_id: Mapped[UUID]
    from_status: Mapped[str | None]
    to_status: Mapped[str]
    actor_id: Mapped[UUID]
    reason: Mapped[str | None]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=FetchedValue())
