"""The `source` and `artifact` tables (domain-model.md section 3.2)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, FetchedValue, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from threx.persistence.base import Base


class Source(Base):
    """The configured origin of imported information."""

    __tablename__ = "source"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    name: Mapped[str]
    source_type: Mapped[str]
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    # References actor.id; the foreign key lives in the database only.
    created_by: Mapped[UUID]


class Artifact(Base):
    """An original stored file, unique per source and SHA-256."""

    __tablename__ = "artifact"

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=FetchedValue())
    source_id: Mapped[UUID] = mapped_column(ForeignKey("source.id"))
    filename: Mapped[str]
    media_type: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str]
    storage_uri: Mapped[str]
    extraction_status: Mapped[str] = mapped_column(server_default=FetchedValue())
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=FetchedValue()
    )
    created_by: Mapped[UUID]
