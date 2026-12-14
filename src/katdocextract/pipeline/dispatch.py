from __future__ import annotations

import asyncio
import io
import re
import time

from PIL import Image

from katdocextract.detect import Detected, DocType
from katdocextract.errors import unprocessable, unsupported_type
from katdocextract.libreoffice import TARGETS
from katdocextract.pipeline.base import Method, PageResult
from katdocextract.pipeline.images import extract_image
from katdocextract.pipeline.office import (
    IMAGE_TOKEN_RE,
    OfficeOptions,
    OfficeParseError,
    OfficeResult,
    convert_office,
)
from katdocextract.pipeline.text import extract_text
from katdocextract.services import Services
from katdocextract.vlm.client import VlmError

_PASSTHROUGH = {DocType.TEXT, DocType.MARKDOWN, DocType.JSON, DocType.XML}
_OFFICE = {DocType.DOCX, DocType.PPTX, DocType.XLSX, DocType.ODT, DocType.ODS, DocType.ODP}
_LEGACY = {DocType.DOC, DocType.PPT, DocType.XLS, DocType.RTF}

IMAGE_NOT_TRANSCRIBED = "[Bild: Text nicht transkribiert]"


async def _resolve_images(result: OfficeResult, services: Services, slots: asyncio.Semaphore) -> list[PageResult]:
    """Put the transcription of every embedded image where the image was."""
    texts: dict[int, str] = {}
    problems: dict[int, str] = {}

    async def read(index: int) -> None:
        if not services.vlm.configured:
            problems[index] = "embedded_image_not_transcribed"
            return
        embedded = result.images[index]
        image = await asyncio.to_thread(lambda: Image.open(io.BytesIO(embedded.png)).convert("RGB"))
        try:
            transcription = await services.transcriber.transcribe(image, False, slots)
        except VlmError as exc:
            problems[index] = f"embedded_image_failed:{exc.reason}"
            return
        texts[index] = transcription.text
        if transcription.warnings:
            problems[index] = "embedded_image:" + ",".join(transcription.warnings)

    await asyncio.gather(*(read(i) for i in result.images))

    pages = []
    for page_index, page in enumerate(result.pages):
        warnings = list(page.warnings)
        used_vlm = False

        def replace(match: re.Match[str], warnings: list[str] = warnings) -> str:
            nonlocal used_vlm
            index = int(match.group(1))
            if index not in result.images:
                return ""  # small image (logo, icon): skipped
            if index in problems and problems[index] not in warnings:
                warnings.append(problems[index])
            if index in texts:
                used_vlm = True
                return texts[index]  # may be empty: a picture without text
            return IMAGE_NOT_TRANSCRIBED

        markdown = IMAGE_TOKEN_RE.sub(replace, page.markdown)
        markdown = "\n\n".join(part for part in (p.strip("\n") for p in markdown.split("\n\n")) if part.strip())
        method: Method = "mixed" if used_vlm else "docling"
        pages.append(PageResult(index=page_index, markdown=markdown, method=method, warnings=warnings))
    return pages


async def _office(data: bytes, kind: str, services: Services, slots: asyncio.Semaphore) -> list[PageResult]:
    s = services.settings
    opts = OfficeOptions(
        embedded_image_min_px=s.embedded_image_min_px,
        include_speaker_notes=s.include_speaker_notes,
        max_sheet_cells=s.max_sheet_cells,
        table_html_for_spans=s.table_html_for_spans,
    )
    try:
        result = await services.pool.run(convert_office, data, kind, opts)
    except OfficeParseError:
        raise unprocessable("The document is damaged or could not be parsed.") from None
    return await _resolve_images(result, services, slots)


async def extract(data: bytes, detected: Detected, services: Services) -> list[PageResult]:
    """Turn one document into pages. Raises ApiError for whole-document failures."""
    started = time.perf_counter()
    kind = detected.type
    if kind is DocType.EMPTY:
        raise unprocessable("The document is empty.")
    if kind is DocType.UNKNOWN:
        raise unsupported_type("Unsupported or unrecognised file type.")
    if kind is DocType.ZIP:
        raise unsupported_type("ZIP archives are not supported.")

    # Per-request cap on parallel VLM calls so one large document cannot starve the others.
    slots = asyncio.Semaphore(services.settings.vlm_request_concurrency)

    if kind in _PASSTHROUGH:
        pages = extract_text(data, detected)
    elif kind in _OFFICE:
        pages = await _office(data, kind.value, services, slots)
    elif kind is DocType.IMAGE:
        pages = await extract_image(data, services, slots)
    elif kind in _LEGACY:
        assert kind.value in TARGETS
        converted, new_kind = await services.libreoffice.convert(data, kind.value)
        pages = await _office(converted, new_kind, services, slots)
    else:
        raise unsupported_type(f"File type '{kind.value}' is not supported yet.")

    if len(pages) > services.settings.max_pages:
        raise unprocessable(f"The document has more than {services.settings.max_pages} pages.", "too_many_pages")
    elapsed = int((time.perf_counter() - started) * 1000)
    for page in pages:
        page.duration_ms = page.duration_ms or elapsed
    return pages
