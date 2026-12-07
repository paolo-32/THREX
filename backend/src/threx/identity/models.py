from dataclasses import dataclass
from typing import Literal
from uuid import UUID

ActorKind = Literal["user", "system", "service"]
Role = Literal["viewer", "analyst", "admin"]


@dataclass(frozen=True, slots=True)
class Actor:
    """Who performs an action (domain-model.md section 3.1)."""

    id: UUID
    name: str
    kind: ActorKind
    role: Role
