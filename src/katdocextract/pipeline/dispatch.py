from __future__ import annotations

import asyncio
import time

from katdocextract.detect import Detected, DocType
from katdocextract.errors import ApiError, unprocessable, unsupported_type
from katdocextract.libreoffice import TARGETS
from katdocextract.pipeline import embedded
from katdocextract.pipeline.base import PageResult
from katdocextract.pipeline.images import extract_image
from katdocextract.pipeline.office import (
    OfficeOptions,
    OfficeParseError,
    OfficeResult,
    convert_office,
)
from katdocextract.pipeline.pdf import extract_pdf
from katdocextract.pipeline.text import extract_text
from katdocextract.services import Services

_PASSTHROUGH = {DocType.TEXT, DocType.MARKDOWN, DocType.JSON, DocType.XML}
_OFFICE = {DocType.DOCX, DocType.PPTX, DocType.XLSX, DocType.ODT, DocType.ODS, DocType.ODP}
_LEGACY = {DocType.DOC, DocType.PPT, DocType.XLS, DocType.RTF}


async def _resolve_images(result: OfficeResult, services: Services, slots: asyncio.Semaphore) -> list[PageResult]:
    """Put the transcription of every embedded image where the image was."""
    resolved = await embedded.resolve([(p.markdown, p.warnings) for p in result.pages], result.images, services, slots)
    return [
        PageResult(index=i, markdown=markdown, method="mixed" if used_vlm else "docling", warnings=warnings)
        for i, (markdown, warnings, used_vlm) in enumerate(resolved)
    ]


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


async def _extract(
    data: bytes, detected: Detected, services: Services, deadline: float, wanted: set[int] | None
) -> list[PageResult]:
    kind = detected.type
    # Per-request cap on parallel VLM calls so one large document cannot starve the others.
    slots = asyncio.Semaphore(services.settings.vlm_request_concurrency)

    if kind in _PASSTHROUGH:
        return extract_text(data, detected)
    if kind in _OFFICE:
        return await _office(data, kind.value, services, slots)
    if kind is DocType.IMAGE:
        return await extract_image(data, services, slots)
    if kind is DocType.PDF:
        return await extract_pdf(data, services, slots, deadline, wanted)
    if kind in _LEGACY or kind is DocType.ODG:
        assert kind.value in TARGETS
        converted, new_kind = await services.libreoffice.convert(data, kind.value)
        if new_kind == "pdf":  # drawings have no text structure to convert to
            return await extract_pdf(converted, services, slots, deadline, wanted)
        return await _office(converted, new_kind, services, slots)
    raise unsupported_type(f"File type '{kind.value}' is not supported yet.")


async def extract(
    data: bytes, detected: Detected, services: Services, wanted: set[int] | None = None
) -> list[PageResult]:
    """Turn one document into pages. Raises ApiError for whole-document failures.

    `wanted` lets paginated formats skip pages nobody asked for; the caller still filters.
    """
    started = time.perf_counter()
    kind = detected.type
    if kind is DocType.EMPTY:
        raise unprocessable("The document is empty.")
    if kind is DocType.UNKNOWN:
        raise unsupported_type("Unsupported or unrecognised file type.")
    if kind is DocType.ZIP:
        raise unsupported_type("ZIP archives are not supported.")

    budget = services.settings.request_budget_s
    deadline = asyncio.get_running_loop().time() + budget
    try:
        # PDFs deliver what is finished at the deadline; the hard timeout is the backstop for everything else.
        async with asyncio.timeout(budget + 5):
            pages = await _extract(data, detected, services, deadline, wanted)
    except TimeoutError:
        raise ApiError(504, "budget_exceeded", "The document could not be processed within the time budget.") from None

    if len(pages) > services.settings.max_pages:
        raise unprocessable(f"The document has more than {services.settings.max_pages} pages.", "too_many_pages")
    elapsed = int((time.perf_counter() - started) * 1000)
    for page in pages:
        page.duration_ms = page.duration_ms or elapsed
    return pages
