"""FastAPI dependencies: `current_actor` and `require` (ADR-017)."""

import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from threx.core.config import get_settings
from threx.core.errors import Forbidden, Unauthenticated
from threx.identity.models import Actor
from threx.identity.service import get_actor_by_name
from threx.persistence.db import get_session

log = logging.getLogger(__name__)


def current_actor(session: Annotated[Session, Depends(get_session)]) -> Actor:
    """The actor named by the `local_actor` setting, looked up on every request.

    Nothing in the request (header, cookie, query, body) can select or override it.
    An unknown name answers 401 with a generic body that does not echo the name.
    """
    actor = get_actor_by_name(session, get_settings().local_actor)
    if actor is None:
        log.warning("configured local actor does not exist in the actor table")
        raise Unauthenticated()
    return actor


def require(check: Callable[[Actor], bool]) -> Callable[..., Actor]:
    """The single way to attach a permission function to an endpoint.

    Use as `Depends(require(can_review))`. A refusal is 403 with a generic body;
    which check failed is logged on the server only.
    """

    def dependency(actor: Annotated[Actor, Depends(current_actor)]) -> Actor:
        if not check(actor):
            log.warning("permission %s refused for actor %s", check.__name__, actor.name)
            raise Forbidden()
        return actor

    return dependency
