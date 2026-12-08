"""Source registration and artifact storage against a real database."""

import hashlib
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from threx.core.errors import Conflict, InvalidInput
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.persistence.db import get_session_factory
from threx.sources import service
from threx.sources.models import Artifact, Source
from threx.sources.service import register_source, store_artifact
from threx.sources.storage import LocalFileStorage

pytestmark = pytest.mark.db

CONTENT = b"id,name\n1,Acme\n"


@pytest.fixture
def session(app_db: URL) -> Iterator[Session]:
    with get_session_factory()() as db_session:
        yield db_session


@pytest.fixture
def actor(session: Session) -> Actor:
    found = get_actor_by_name(session, "system")
    assert found is not None
    return found


@pytest.fixture
def storage(tmp_path: Path) -> LocalFileStorage:
    return LocalFileStorage(tmp_path)


def _count(session: Session, model: type[Source] | type[Artifact]) -> int:
    return session.scalar(select(func.count()).select_from(model))


def _store(session, storage, source, actor, content=CONTENT, filename="a.csv") -> Artifact:
    return store_artifact(session, storage, source, filename, "text/csv", content, actor)


# --- register_source ---------------------------------------------------------


def test_register_source_records_the_actor(session: Session, actor: Actor):
    source = register_source(session, "registry", "csv", actor)
    session.commit()

    assert source.id is not None
    assert source.created_at is not None
    assert source.created_by == actor.id
    assert source.configuration == {}


def test_register_source_keeps_the_configuration(session: Session, actor: Actor):
    configuration = {"mapping": {"version": 1}}
    source = register_source(session, "registry", "csv", actor, configuration)
    session.commit()
    session.expire_all()

    assert session.get(Source, source.id).configuration == configuration


def test_any_non_empty_source_type_is_accepted(session: Session, actor: Actor):
    assert register_source(session, "odd", "carrier-pigeon", actor).source_type == "carrier-pigeon"


@pytest.mark.parametrize(
    ("name", "source_type"), [("", "csv"), ("  ", "csv"), ("x", ""), ("x", " \t")]
)
def test_empty_name_or_type_is_rejected(
    session: Session, actor: Actor, name: str, source_type: str
):
    with pytest.raises(InvalidInput):
        register_source(session, name, source_type, actor)
    assert _count(session, Source) == 0


def test_duplicate_name_is_a_conflict_and_the_transaction_survives(session: Session, actor: Actor):
    register_source(session, "registry", "csv", actor)

    with pytest.raises(Conflict):
        register_source(session, "registry", "csv", actor)
    register_source(session, "orders", "csv", actor)
    session.commit()

    assert _count(session, Source) == 2


# --- store_artifact ----------------------------------------------------------


def test_store_artifact_records_the_file(session: Session, actor: Actor, storage: LocalFileStorage):
    source = register_source(session, "registry", "csv", actor)
    artifact = _store(session, storage, source, actor)
    session.commit()

    sha = hashlib.sha256(CONTENT).hexdigest()
    assert artifact.sha256 == sha
    assert artifact.size_bytes == len(CONTENT)
    assert artifact.extraction_status == "pending"
    assert artifact.created_by == actor.id
    assert artifact.ingested_at is not None
    assert artifact.storage_uri == f"local:{sha[:2]}/{sha}"
    assert (storage.root / sha[:2] / sha).read_bytes() == CONTENT


def test_identical_bytes_reuse_the_artifact_and_keep_the_first_filename(
    session: Session, actor: Actor, storage: LocalFileStorage
):
    source = register_source(session, "registry", "csv", actor)
    first = _store(session, storage, source, actor, filename="first.csv")
    session.commit()
    second = _store(session, storage, source, actor, filename="second.csv")
    session.commit()

    assert second.id == first.id
    assert second.filename == "first.csv"
    assert _count(session, Artifact) == 1


def test_different_bytes_make_different_artifacts(
    session: Session, actor: Actor, storage: LocalFileStorage
):
    source = register_source(session, "registry", "csv", actor)

    first = _store(session, storage, source, actor)
    second = _store(session, storage, source, actor, content=CONTENT + b"2,Beta\n")

    assert first.id != second.id


def test_the_same_bytes_under_two_sources_make_two_artifacts(
    session: Session, actor: Actor, storage: LocalFileStorage
):
    one = register_source(session, "registry", "csv", actor)
    two = register_source(session, "orders", "csv", actor)

    first = _store(session, storage, one, actor)
    second = _store(session, storage, two, actor)

    assert first.id != second.id
    assert first.storage_uri == second.storage_uri


def test_losing_a_concurrent_insert_returns_the_winner(
    session: Session, actor: Actor, storage: LocalFileStorage, monkeypatch: pytest.MonkeyPatch
):
    source = register_source(session, "registry", "csv", actor)
    winner = _store(session, storage, source, actor)
    session.commit()

    # Make the first lookup miss, as if the winner had committed just after it.
    real_find = service._find_artifact
    results = iter([lambda *_: None, real_find])
    monkeypatch.setattr(service, "_find_artifact", lambda *args: next(results)(*args))

    with get_session_factory()() as other:
        assert _store(other, storage, source, actor).id == winner.id
        other.commit()
    assert _count(session, Artifact) == 1


def test_the_service_never_commits(session: Session, actor: Actor, storage: LocalFileStorage):
    source = register_source(session, "registry", "csv", actor)
    _store(session, storage, source, actor)
    session.rollback()

    assert _count(session, Source) == 0
    assert _count(session, Artifact) == 0
