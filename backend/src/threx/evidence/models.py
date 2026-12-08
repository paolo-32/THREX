"""The `observation` table (domain-model.md section 3.2)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, FetchedValue
from sqlalchemy.dialects.postgresql import JSONB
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
