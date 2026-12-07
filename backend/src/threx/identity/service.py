from sqlalchemy import text
from sqlalchemy.orm import Session

from threx.identity.models import Actor


def get_actor_by_name(session: Session, name: str) -> Actor | None:
    row = session.execute(
        text("SELECT id, name, kind, role FROM actor WHERE name = :name"),
        {"name": name},
    ).one_or_none()
    if row is None:
        return None
    return Actor(id=row.id, name=row.name, kind=row.kind, role=row.role)
