"""Health check: the only route that does not depend on current_actor (ADR-017)."""

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
