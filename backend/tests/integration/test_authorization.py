"""current_actor and require against a real database (ADR-012, ADR-017)."""

import logging
from collections.abc import Iterator
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from threx.core.errors import register_error_handlers
from threx.identity.dependencies import current_actor, require
from threx.identity.models import Actor
from threx.identity.permissions import can_create_assertions, can_manage_actors, can_review

pytestmark = pytest.mark.db


def _build_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/whoami")
    def whoami(actor: Annotated[Actor, Depends(current_actor)]) -> dict:
        return {"name": actor.name, "role": actor.role}

    @app.post("/review")
    def review(actor: Annotated[Actor, Depends(require(can_review))]) -> dict:
        return {"by": actor.name}

    @app.post("/assertions")
    def create_assertion(actor: Annotated[Actor, Depends(require(can_create_assertions))]) -> dict:
        return {"by": actor.name}

    @app.post("/actors")
    def manage(actor: Annotated[Actor, Depends(require(can_manage_actors))]) -> dict:
        return {"by": actor.name}

    return app


@pytest.fixture
def client(app_db: URL) -> Iterator[TestClient]:
    with TestClient(_build_app()) as test_client:
        yield test_client


@pytest.fixture
def add_actor(app_db: URL):
    def _add(name: str, kind: str, role: str) -> None:
        engine = create_engine(app_db)
        try:
            with engine.begin() as conn:
                conn.execute(
                    text("INSERT INTO actor (name, kind, role) VALUES (:n, :k, :r)"),
                    {"n": name, "k": kind, "r": role},
                )
        finally:
            engine.dispose()

    return _add


def _act_as(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    from threx.core.config import get_settings

    monkeypatch.setenv("THREX_LOCAL_ACTOR", name)
    get_settings.cache_clear()


# --- current_actor -----------------------------------------------------------


def test_default_actor_is_the_local_analyst(client: TestClient):
    response = client.get("/whoami")

    assert response.status_code == 200
    assert response.json() == {"name": "local", "role": "analyst"}


def test_the_configured_actor_can_be_switched_to_admin(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    _act_as(monkeypatch, "admin")

    assert client.get("/whoami").json() == {"name": "admin", "role": "admin"}


def test_unknown_actor_is_401_with_a_generic_body(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
):
    _act_as(monkeypatch, "ghost-actor-name")

    response = client.get("/whoami")

    assert response.status_code == 401
    assert response.json() == {
        "error": {"code": "unauthenticated", "message": "Authentication required."}
    }
    assert "ghost-actor-name" not in response.text


def test_actor_is_looked_up_on_every_request(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    assert client.get("/whoami").json()["name"] == "local"
    _act_as(monkeypatch, "admin")
    assert client.get("/whoami").json()["name"] == "admin"
    _act_as(monkeypatch, "nobody")
    assert client.get("/whoami").status_code == 401


def test_nothing_in_the_request_can_select_the_actor(client: TestClient):
    client.cookies.set("actor", "admin")
    response = client.request(
        "GET",
        "/whoami",
        params={"actor": "admin", "actor_name": "admin", "as": "admin"},
        headers={
            "X-Actor": "admin",
            "X-THREX-Actor": "admin",
            "X-User": "admin",
            "Authorization": "Bearer admin",
        },
        json={"actor": "admin"},
    )

    assert response.json() == {"name": "local", "role": "analyst"}


# --- require / roles ---------------------------------------------------------


def test_analyst_may_review_and_create_assertions_but_not_manage_actors(client: TestClient):
    assert client.post("/review").status_code == 200
    assert client.post("/assertions").status_code == 200
    assert client.post("/actors").status_code == 403


def test_admin_may_do_everything(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    _act_as(monkeypatch, "admin")

    for path in ("/review", "/assertions", "/actors"):
        assert client.post(path).status_code == 200


def test_viewer_cannot_review_create_assertions_or_manage(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, add_actor
):
    add_actor("vic", "user", "viewer")
    _act_as(monkeypatch, "vic")

    assert client.get("/whoami").status_code == 200  # reading is allowed
    for path in ("/review", "/assertions", "/actors"):
        assert client.post(path).status_code == 403


def test_refusal_is_generic_and_logged_on_the_server(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    add_actor,
    caplog: pytest.LogCaptureFixture,
):
    add_actor("vic", "user", "viewer")
    _act_as(monkeypatch, "vic")

    with caplog.at_level(logging.WARNING, logger="threx.identity.dependencies"):
        response = client.post("/review")

    assert response.status_code == 403
    assert response.json() == {
        "error": {"code": "forbidden", "message": "You are not allowed to do this."}
    }
    assert "can_review" not in response.text
    assert "vic" not in response.text
    assert "can_review" in caplog.text
    assert "vic" in caplog.text
