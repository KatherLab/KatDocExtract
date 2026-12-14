from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready() -> dict[str, object]:
    # Component checks (docling, libreoffice, vlm) are added with the milestones that introduce them.
    return {"status": "ready", "components": {}}
