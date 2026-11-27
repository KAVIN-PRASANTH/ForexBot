"""Simple liveness route for cloud deployment smoke checks."""
from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()


@router.get("/", summary="Health check")
def health_check() -> dict[str, str]:
    """Return a minimal liveness payload."""
    return {"status": "ok"}
