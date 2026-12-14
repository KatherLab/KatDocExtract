"""POST /v1/ocr – Mistral-OCR-compatible."""

from __future__ import annotations

import base64
import binascii
import time

from fastapi import APIRouter, Depends, Request

from katdocextract.auth import require_api_key
from katdocextract.config import Settings
from katdocextract.detect import detect
from katdocextract.errors import ApiError, bad_request, too_large
from katdocextract.filestore import FileStore
from katdocextract.logging import content_hash, log
from katdocextract.pipeline import PageResult, extract
from katdocextract.schemas import (
    DocumentRef,
    Extraction,
    OCRPage,
    OCRRequest,
    OCRResponse,
    PageDimensions,
    UsageInfo,
)
from katdocextract.signing import Signer

router = APIRouter()


def _decode_data_url(url: str, limit: int) -> tuple[bytes, str]:
    header, sep, payload = url.partition(",")
    if not sep or ";base64" not in header.lower():
        raise bad_request("Only base64 data URLs are supported.", "bad_url")
    if len(payload) * 3 // 4 > limit + 3:
        raise too_large(f"Document exceeds the limit of {limit // (1024 * 1024)} MB.")
    try:
        data = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError):
        raise bad_request("The data URL is not valid base64.", "bad_url") from None
    return data, header[5:].split(";", 1)[0]


def _load(doc: DocumentRef, store: FileStore, signer: Signer, limit: int) -> tuple[bytes, str | None, str | None]:
    """Return (bytes, filename hint, declared mime). Never performs a network request."""
    if doc.type == "file":
        if not doc.file_id:
            raise bad_request("document.file_id is required for type 'file'.")
        stored = store.get(doc.file_id)
        return stored.data, stored.filename, stored.declared_mime
    if doc.type == "document_url":
        url = doc.document_url
    elif doc.type == "image_url":
        url = doc.image_url.get("url") if isinstance(doc.image_url, dict) else doc.image_url
    else:
        raise bad_request("document.type must be one of: document_url, image_url, file.")
    if not isinstance(url, str) or not url:
        raise bad_request(f"document.{doc.type} is required.")
    if url[:5].lower() == "data:":
        data, mime = _decode_data_url(url, limit)
        return data, doc.document_name, mime
    file_id = signer.resolve_own_url(url)
    if file_id is None:
        raise bad_request(
            "Remote URLs are not fetched. Send a data URL, a file_id, or a signed URL issued by this service.",
            "bad_url",
        )
    stored = store.get(file_id)
    return stored.data, stored.filename, stored.declared_mime


def _to_page(page: PageResult, extended: bool) -> OCRPage:
    dims = None
    if page.dpi and page.width and page.height:
        dims = PageDimensions(dpi=page.dpi, width=page.width, height=page.height)
    return OCRPage(
        index=page.index,
        markdown=page.markdown,
        dimensions=dims,
        x_extraction=Extraction(method=page.method, duration_ms=page.duration_ms, warnings=page.warnings)
        if extended
        else None,
    )


@router.post(
    "/ocr",
    response_model=OCRResponse,
    response_model_exclude_unset=False,
    dependencies=[Depends(require_api_key)],
)
async def ocr(request: Request, body: OCRRequest) -> OCRResponse:
    settings: Settings = request.app.state.settings
    started = time.perf_counter()
    data, filename, mime = _load(
        body.document, request.app.state.filestore, request.app.state.signer, settings.max_file_bytes
    )
    if len(data) > settings.max_file_bytes:
        raise too_large(f"Document exceeds the limit of {settings.max_file_mb} MB.")
    detected = detect(data, filename, mime)
    request.state.doc_type = detected.label
    request.state.doc_bytes = len(data)

    pages = await extract(
        data, detected, request.app.state.services, set(body.pages) if body.pages is not None else None
    )
    if body.pages is not None:
        wanted = set(body.pages)
        pages = [p for p in pages if p.index in wanted]
        if not pages:
            raise bad_request("None of the requested pages exist in the document.")
    request.app.state.services.metrics.page_results(pages)
    if all(p.failed for p in pages):
        raise ApiError(500, "page_failed", "No page of the document could be processed.")

    log.info(
        "ocr_done",
        extra={
            "hash": content_hash(data),
            "doc_type": detected.label,
            "bytes": len(data),
            "pages": len(pages),
            "methods": sorted({p.method for p in pages}),
            "failed_pages": [p.index for p in pages if p.failed],
            "duration_ms": int((time.perf_counter() - started) * 1000),
        },
    )
    return OCRResponse(
        model=settings.model_label,
        pages=[_to_page(p, settings.extended_response) for p in pages],
        usage_info=UsageInfo(pages_processed=len(pages), doc_size_bytes=len(data)),
    )
