"""Permission functions (ADR-012, architecture.md section 8).

Roles: `viewer` reads; `analyst` also reviews, creates assertions, writes
investigations and retires entities; `admin` can do everything, including
reactivating retired entities and managing actors.

The database enforces actor *kind* rules separately (only a `user` actor can accept
a match, merge or unmerge). These functions only decide by role.
"""

from threx.identity.models import Actor

_ANALYST_AND_UP = frozenset({"analyst", "admin"})


def can_read(actor: Actor) -> bool:
    return actor.role in {"viewer", "analyst", "admin"}


def can_review(actor: Actor) -> bool:
    """Review matches, change assertion status, merge and unmerge entities."""
    return actor.role in _ANALYST_AND_UP


def can_create_assertions(actor: Actor) -> bool:
    return actor.role in _ANALYST_AND_UP


def can_write_investigations(actor: Actor) -> bool:
    return actor.role in _ANALYST_AND_UP


def can_retire_entities(actor: Actor) -> bool:
    return actor.role in _ANALYST_AND_UP


def can_reactivate_entities(actor: Actor) -> bool:
    return actor.role == "admin"


def can_manage_actors(actor: Actor) -> bool:
    return actor.role == "admin"


def can_read_evidence(actor: Actor, evidence: object) -> bool:
    """Evidence visibility. Returns true for now (OQ-008); per-source rules go here."""
    return can_read(actor)
