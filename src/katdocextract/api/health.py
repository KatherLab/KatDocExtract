from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from katdocextract.services import Services

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request) -> JSONResponse:
    services: Services = request.app.state.services
    # LibreOffice is only required where it is installed; without it legacy formats answer 415.
    components = {"docling": services.pool.ready}
    if services.libreoffice.available:
        components["libreoffice"] = services.libreoffice_ok
    if services.vlm.configured:
        components["vlm"] = await services.vlm.check()
    ok = all(components.values())
    return JSONResponse(
        {"status": "ready" if ok else "not_ready", "components": components}, status_code=200 if ok else 503
    )
