"""An artifact's extraction status (ingestion-contract.md section 2)."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from threx.core.errors import InvalidInput
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.persistence.db import get_session_factory
from threx.sources.models import Artifact
from threx.sources.service import register_source, set_extraction_status, store_artifact
from threx.sources.storage import LocalFileStorage

pytestmark = pytest.mark.db


@pytest.fixture
def session(app_db: URL) -> Iterator[Session]:
    with get_session_factory()() as db_session:
        yield db_session


@pytest.fixture
def artifact(session: Session, tmp_path: Path) -> Artifact:
    system = get_actor_by_name(session, "system")
    assert isinstance(system, Actor)
    source = register_source(session, "registry", "csv", system)
    stored = store_artifact(
        session,
        LocalFileStorage(tmp_path),
        source,
        "r.csv",
        "text/csv",
        b"a\n1\n",
        system,
    )
    session.commit()
    return stored


def test_a_new_artifact_is_pending(artifact: Artifact):
    assert artifact.extraction_status == "pending"


def test_the_status_moves_to_done_or_failed_and_the_latest_parse_decides(
    session: Session, artifact: Artifact
):
    set_extraction_status(session, artifact, "failed")
    session.commit()
    session.expire_all()
    assert session.get(Artifact, artifact.id).extraction_status == "failed"

    set_extraction_status(session, artifact, "done")
    session.commit()
    session.expire_all()
    assert session.get(Artifact, artifact.id).extraction_status == "done"


def test_only_done_and_failed_can_be_set(session: Session, artifact: Artifact):
    for status in ("pending", "not_applicable", "other"):
        with pytest.raises(InvalidInput):
            set_extraction_status(session, artifact, status)  # type: ignore[arg-type]
    assert artifact.extraction_status == "pending"


def test_setting_the_same_status_again_changes_nothing(session: Session, artifact: Artifact):
    set_extraction_status(session, artifact, "done")
    set_extraction_status(session, artifact, "done")
    session.commit()
    assert artifact.extraction_status == "done"
