from uuid import uuid4

import pytest

from threx.identity import permissions as p
from threx.identity.models import Actor


def _actor(role: str, kind: str = "user") -> Actor:
    return Actor(id=uuid4(), name=f"{role}-test", kind=kind, role=role)  # type: ignore[arg-type]


# check -> roles that pass it (architecture.md section 8)
MATRIX = {
    p.can_read: {"viewer", "analyst", "admin"},
    p.can_review: {"analyst", "admin"},
    p.can_create_assertions: {"analyst", "admin"},
    p.can_write_investigations: {"analyst", "admin"},
    p.can_retire_entities: {"analyst", "admin"},
    p.can_reactivate_entities: {"admin"},
    p.can_manage_actors: {"admin"},
}


@pytest.mark.parametrize("check", list(MATRIX), ids=lambda c: c.__name__)
@pytest.mark.parametrize("role", ["viewer", "analyst", "admin"])
def test_role_matrix(check, role: str):
    assert check(_actor(role)) is (role in MATRIX[check])


@pytest.mark.parametrize("role", ["viewer", "analyst", "admin"])
def test_can_read_evidence_is_true_for_every_role(role: str):
    assert p.can_read_evidence(_actor(role), object()) is True
