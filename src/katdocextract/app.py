from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from httpx2 import AsyncBaseTransport
from starlette.formparsers import MultiPartParser

from katdocextract import __version__
from katdocextract.api import files, health, ocr
from katdocextract.config import Settings, get_settings
from katdocextract.errors import install_error_handlers
from katdocextract.filestore import FileStore
from katdocextract.libreoffice import LibreOffice, find_soffice
from katdocextract.logging import log, setup_logging
from katdocextract.middleware import RequestGuard
from katdocextract.pipeline.pdf import pdf_options
from katdocextract.services import Services
from katdocextract.signing import FILES_PREFIXES, Signer
from katdocextract.vlm.client import VlmClient
from katdocextract.vlm.ocr import Transcriber
from katdocextract.vlm.profiles import load_profile
from katdocextract.workers import WorkerPool

# Aliases for POST /ocr. LibreChat uses baseURL as-is when it ends in /ocr, else appends /ocr.
OCR_PREFIXES = ("/v1", "")


def create_app(settings: Settings | None = None, vlm_transport: AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    api_keys = settings.load_api_keys()
    if not api_keys:
        if not settings.allow_no_auth:
            raise RuntimeError(
                "No API keys configured. Set API_KEYS or API_KEYS_FILE (or ALLOW_NO_AUTH=true for local development)."
            )
        log.warning(
            "AUTH DISABLED: running without API keys (ALLOW_NO_AUTH=true). Never use this outside local development."
        )

    # Keep uploads in RAM: Starlette would otherwise spill parts above 1 MB to a temp file on disk.
    MultiPartParser.spool_max_size = settings.max_file_bytes + 1024 * 1024

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        services: Services = app.state.services
        app.state.filestore.start()
        await services.pool.start()
        services.libreoffice_ok = await services.libreoffice.self_test()
        log.info(
            "startup",
            extra={
                "version": __version__,
                "auth": bool(api_keys),
                "libreoffice": services.libreoffice_ok,
                "vlm_profile": profile.name,
                "vlm_configured": vlm.configured,
            },
        )
        services.metrics.serve(settings.metrics_host, settings.metrics_port)
        yield
        services.metrics.stop()
        await services.pool.stop()
        await services.vlm.aclose()
        await app.state.filestore.stop()

    app = FastAPI(
        title="KatDocExtract",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.api_keys = api_keys
    app.state.signer = Signer(settings.load_signing_secret(), settings.public_path)
    app.state.filestore = FileStore(settings.file_ttl_s, settings.filestore_max_bytes)

    profile = load_profile(settings)
    vlm = VlmClient(settings, profile, transport=vlm_transport)
    services = Services(
        settings=settings,
        vlm=vlm,
        transcriber=Transcriber(vlm),
        pool=WorkerPool("docling", settings.docling_workers, settings.worker_queue_max),
        libreoffice=LibreOffice(
            find_soffice(settings.libreoffice_cmd), settings.libreoffice_timeout_s, settings.libreoffice_concurrency
        ),
    )

    services.pool.pdf_options = pdf_options(services)
    app.state.services = services

    install_error_handlers(app)
    # Largest legitimate body: a base64 data URL of a max-size file inside JSON.
    services.metrics.watch(services, app.state.filestore)
    app.add_middleware(
        RequestGuard,
        max_body_bytes=settings.max_file_bytes * 4 // 3 + 1024 * 1024,
        metrics=services.metrics,
        public_path=settings.public_path,
    )

    app.include_router(health.router)
    for prefix in OCR_PREFIXES:
        app.include_router(ocr.router, prefix=prefix)
    for prefix in FILES_PREFIXES:
        app.include_router(files.router, prefix=prefix)
    if settings.enable_ui:
        from katdocextract.api import ui

        app.include_router(ui.router)
    return app
