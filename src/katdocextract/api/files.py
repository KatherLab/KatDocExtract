"""Mistral-compatible files API on top of the volatile store."""

from __future__ import annotations

import time

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile

from katdocextract.auth import require_api_key
from katdocextract.detect import detect
from katdocextract.errors import ApiError, not_found, too_large
from katdocextract.filestore import FileStore, StoredFile
from katdocextract.logging import content_hash, log
from katdocextract.schemas import DeletedFile, FileObject, SignedURL
from katdocextract.signing import Signer

router = APIRouter()
_CHUNK = 1024 * 1024


def _store(request: Request) -> FileStore:
    store: FileStore = request.app.state.filestore
    return store


def _signer(request: Request) -> Signer:
    signer: Signer = request.app.state.signer
    return signer


def _file_object(f: StoredFile) -> FileObject:
    return FileObject(
        id=f.id,
        bytes=f.size,
        created_at=f.created_at,
        filename=f.filename,
        purpose=f.purpose,
        mimetype=f.declared_mime,
    )


@router.post("/files", response_model=FileObject, dependencies=[Depends(require_api_key)])
async def upload_file(request: Request, file: UploadFile = File(...), purpose: str = Form("ocr")) -> FileObject:
    limit: int = request.app.state.settings.max_file_bytes
    chunks: list[bytes] = []
    size = 0
    while chunk := await file.read(_CHUNK):
        size += len(chunk)
        if size > limit:
            raise too_large(f"File exceeds the limit of {limit // (1024 * 1024)} MB.")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise ApiError(422, "invalid_document", "The uploaded file is empty.")
    stored = _store(request).put(data, file.filename or "upload", file.content_type or "", purpose)
    log.info(
        "file_uploaded",
        extra={
            "file_id": stored.id,
            "hash": content_hash(data),
            "bytes": size,
            "doc_type": detect(data).label,
        },
    )
    return _file_object(stored)


@router.get("/files/{file_id}", response_model=FileObject, dependencies=[Depends(require_api_key)])
async def file_metadata(request: Request, file_id: str) -> FileObject:
    return _file_object(_store(request).get(file_id))


@router.get("/files/{file_id}/url", response_model=SignedURL, dependencies=[Depends(require_api_key)])
async def signed_url(request: Request, file_id: str, expiry: float = Query(24, gt=0)) -> SignedURL:
    """`expiry` is in hours (Mistral semantics). The link never outlives the stored file."""
    stored = _store(request).get(file_id)
    expires_at = int(min(time.time() + expiry * 3600, stored.expires_at))
    # Mirror the prefix the client used (/v1, /, /ocr, /v1/ocr) so the link stays inside its allowed base URL.
    public = request.app.state.settings.public_base_url.rstrip("/")
    # Behind a proxy the request URL is the internal one; PUBLIC_BASE_URL says how clients reach us.
    address = public + request.url.path if public else str(request.url).split("?", 1)[0]
    base = address.removesuffix("/url")
    return SignedURL(url=f"{base}/content?{_signer(request).query(file_id, expires_at)}")


@router.get("/files/{file_id}/content")
async def file_content(request: Request, file_id: str, expires: int = Query(...), sig: str = Query(...)) -> Response:
    """Download with a valid signature only; the signature is the credential."""
    if not _signer(request).verify(file_id, expires, sig):
        raise ApiError(403, "bad_url", "Invalid or expired signature.")
    stored = _store(request).get(file_id)
    return Response(stored.data, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.delete("/files/{file_id}", response_model=DeletedFile, dependencies=[Depends(require_api_key)])
async def delete_file(request: Request, file_id: str) -> DeletedFile:
    if not _store(request).delete(file_id):
        raise not_found()
    log.info("file_deleted", extra={"file_id": file_id})
    return DeletedFile(id=file_id, deleted=True)
