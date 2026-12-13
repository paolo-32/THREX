"""Reading the predicate registry (domain-model.md section 3.5).

The registry is reference data written by migrations. The database checks every
assertion against it, so these reads are for the application and the API.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from threx.evidence.models import Predicate


def get_predicate(session: Session, name: str) -> Predicate | None:
    return session.get(Predicate, name)


def list_predicates(session: Session) -> list[Predicate]:
    return list(session.scalars(select(Predicate).order_by(Predicate.name)))
