"""The `ingestion_run` and `sighting` tables (ingestion-contract.md sections 10 and 12)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, FetchedValue, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from threx.persistence.base import Base


class IngestionRun(Base):
    """One import of one file: opened `running`, closed with a status and statistics."""

    __tablename__ = "ingestion_run"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    # References source.id; the foreign key lives in the database only.
    source_id: Mapped[UUID]
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(server_default=FetchedValue())
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=FetchedValue())
    # References actor.id; the foreign key lives in the database only.
    started_by: Mapped[UUID]


class Sighting(Base):
    """A run saw an observation (ADR-016). Append-only."""

    __tablename__ = "sighting"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    ingestion_run_id: Mapped[UUID] = mapped_column(ForeignKey("ingestion_run.id"))
    # References observation.id; the foreign key lives in the database only.
    observation_id: Mapped[UUID]
    seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
