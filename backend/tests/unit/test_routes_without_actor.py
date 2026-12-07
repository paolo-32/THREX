"""Every route except the health check must reach `current_actor` (ADR-017).

The checker follows dependencies at any depth. It is itself tested against small
apps, so the check on the real app cannot pass vacuously.
"""

from collections.abc import Iterable, Iterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.dependencies.utils import get_dependant
from fastapi.routing import APIRoute

from threx.identity.dependencies import current_actor, require
from threx.identity.models import Actor
from threx.identity.permissions import can_read, can_review
from threx.main import create_app

HEALTH = ("GET", "/api/v1/health")
# Served by FastAPI itself from the generated OpenAPI contract; they expose no data.
FASTAPI_BUILTIN_PATHS = {"/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


def _reaches_current_actor(dependant: Dependant) -> bool:
    return any(
        sub.call is current_actor or _reaches_current_actor(sub) for sub in dependant.dependencies
    )


def _depends_reaches_current_actor(depends: Any) -> bool:
    if depends.dependency is current_actor:
        return True
    return _reaches_current_actor(get_dependant(path="/", call=depends.dependency))


def _walk(
    routes: Iterable[Any], prefix: str, inherited: list[Any]
) -> Iterator[tuple[str, str, bool]]:
    """Yield (method, full path, reaches current_actor) for every API route.

    FastAPI keeps `include_router(...)` as a lazy object holding the router, its prefix
    and the dependencies given at include time. Router-level dependencies are already part
    of each route's own dependency tree. Anything not understood is reported, never skipped.
    """
    for route in routes:
        if hasattr(route, "original_router") and hasattr(route, "include_context"):
            context = route.include_context
            yield from _walk(
                route.original_router.routes,
                prefix + context.prefix,
                [*inherited, *context.dependencies],
            )
            continue
        path = prefix + getattr(route, "path", "")
        if path in FASTAPI_BUILTIN_PATHS:
            continue
        if not isinstance(route, APIRoute):
            yield "?", f"{path} ({type(route).__name__}, not understood)", False
            continue
        reaches = _reaches_current_actor(route.dependant) or any(
            _depends_reaches_current_actor(d) for d in inherited
        )
        for method in sorted(route.methods):
            yield method, path, reaches


def routes_without_actor(app: FastAPI) -> list[str]:
    return [
        f"{method} {path}"
        for method, path, reaches in _walk(app.routes, "", [])
        if not reaches and (method, path) != HEALTH
    ]


def test_every_route_of_the_real_app_reaches_current_actor():
    assert routes_without_actor(create_app()) == []


def test_checker_flags_an_unguarded_route():
    app = FastAPI()

    @app.get("/open")
    def open_route() -> dict:
        return {}

    assert routes_without_actor(app) == ["GET /open"]


def test_checker_accepts_direct_require_and_deeply_nested_dependencies():
    def level3(actor: Annotated[Actor, Depends(current_actor)]) -> Actor:
        return actor

    def level2(inner: Annotated[Actor, Depends(level3)]) -> Actor:
        return inner

    def level1(inner: Annotated[Actor, Depends(level2)]) -> Actor:
        return inner

    app = FastAPI()
    router = APIRouter(dependencies=[Depends(require(can_read))])

    @app.get("/direct")
    def direct(_: Annotated[Actor, Depends(current_actor)]) -> dict:
        return {}

    @app.post("/guarded", dependencies=[Depends(require(can_review))])
    def guarded() -> dict:
        return {}

    @app.get("/nested")
    def nested(_: Annotated[Actor, Depends(level1)]) -> dict:
        return {}

    @router.get("/via-router")
    def via_router() -> dict:
        return {}

    app.include_router(router)
    assert routes_without_actor(app) == []


def test_checker_flags_a_dependency_that_never_reaches_current_actor():
    def unrelated() -> int:
        return 1

    def wrapper(value: Annotated[int, Depends(unrelated)]) -> int:
        return value

    app = FastAPI()

    @app.get("/looks-guarded")
    def looks_guarded(_: Annotated[int, Depends(wrapper)]) -> dict:
        return {}

    assert routes_without_actor(app) == ["GET /looks-guarded"]


def test_checker_follows_dependencies_given_at_include_time_and_nested_includes():
    guarded_router = APIRouter()
    open_router = APIRouter()

    @guarded_router.get("/a")
    def a() -> dict:
        return {}

    @open_router.get("/b")
    def b() -> dict:
        return {}

    inner = APIRouter()

    @inner.get("/c")
    def c() -> dict:
        return {}

    outer = APIRouter()
    outer.include_router(inner, prefix="/inner", dependencies=[Depends(require(can_read))])

    app = FastAPI()
    app.include_router(guarded_router, prefix="/g", dependencies=[Depends(require(can_read))])
    app.include_router(open_router, prefix="/o")
    app.include_router(outer, prefix="/outer")

    assert routes_without_actor(app) == ["GET /o/b"]


def test_checker_exempts_only_the_exact_health_route():
    app = FastAPI()

    @app.get("/api/v1/health")
    def health() -> dict:
        return {}

    @app.post("/api/v1/health")
    def health_post() -> dict:
        return {}

    assert routes_without_actor(app) == ["POST /api/v1/health"]
