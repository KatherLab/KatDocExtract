from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from katdocextract.detect import Detected, DocType
from katdocextract.errors import ApiError, unprocessable, unsupported_type
from katdocextract.libreoffice import TARGETS
from katdocextract.pipeline import embedded
from katdocextract.pipeline.base import PageResult
from katdocextract.pipeline.container import extract_mail, extract_zip
from katdocextract.pipeline.images import extract_image
from katdocextract.pipeline.office import (
    OfficeOptions,
    OfficeParseError,
    OfficeResult,
    convert_office,
)
from katdocextract.pipeline.pdf import extract_pdf
from katdocextract.pipeline.tabular import extract_csv
from katdocextract.pipeline.text import extract_text
from katdocextract.services import Services

_PASSTHROUGH = {DocType.TEXT, DocType.MARKDOWN, DocType.JSON, DocType.XML}
_OFFICE = {
    DocType.DOCX,
    DocType.PPTX,
    DocType.XLSX,
    DocType.ODT,
    DocType.ODS,
    DocType.ODP,
    DocType.HTML,
    DocType.EPUB,
}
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


@dataclass
class _Request:
    services: Services
    slots: asyncio.Semaphore  # per-request cap on parallel VLM calls, shared with nested documents
    deadline: float
    wanted: set[int] | None


async def _extract(data: bytes, detected: Detected, request: _Request, depth: int = 0) -> list[PageResult]:
    kind = detected.type
    services, slots = request.services, request.slots
    wanted = request.wanted if depth == 0 else None

    async def nested(part: bytes, part_type: Detected, part_depth: int) -> list[PageResult]:
        return await _extract(part, part_type, request, part_depth)

    async def html_to_markdown(html: bytes) -> str:
        return "\n\n".join(page.markdown for page in await _office(html, "html", services, slots))

    if kind is DocType.EMPTY:
        raise unprocessable("The document is empty.")
    if kind is DocType.UNKNOWN:
        raise unsupported_type("Unsupported or unrecognised file type.")
    if kind in _PASSTHROUGH:
        return extract_text(data, detected)
    if kind is DocType.CSV:
        return extract_csv(data, detected, services.settings.max_sheet_cells)
    if kind in _OFFICE:
        return await _office(data, kind.value, services, slots)
    if kind is DocType.IMAGE:
        return await extract_image(data, services, slots)
    if kind is DocType.PDF:
        return await extract_pdf(data, services, slots, request.deadline, wanted)
    if kind in (DocType.EML, DocType.MSG):
        return await extract_mail(data, kind, depth, services, nested, html_to_markdown)
    if kind is DocType.ZIP:
        if not services.settings.allow_zip:
            raise unsupported_type("ZIP archives are not supported.")
        return await extract_zip(data, depth, services, nested)
    if kind in _LEGACY or kind is DocType.ODG:
        assert kind.value in TARGETS
        converted, new_kind = await services.libreoffice.convert(data, kind.value)
        if new_kind == "pdf":  # drawings have no text structure to convert to
            return await extract_pdf(converted, services, slots, request.deadline, wanted)
        return await _office(converted, new_kind, services, slots)
    raise unsupported_type(f"File type '{kind.value}' is not supported.")


async def extract(
    data: bytes, detected: Detected, services: Services, wanted: set[int] | None = None
) -> list[PageResult]:
    """Turn one document into pages. Raises ApiError for whole-document failures.

    `wanted` lets paginated formats skip pages nobody asked for; the caller still filters.
    """
    started = time.perf_counter()
    budget = services.settings.request_budget_s
    deadline = asyncio.get_running_loop().time() + budget
    try:
        # PDFs deliver what is finished at the deadline; the hard timeout is the backstop for everything else.
        async with asyncio.timeout(budget + 5):
            slots = asyncio.Semaphore(services.settings.vlm_request_concurrency)
            pages = await _extract(data, detected, _Request(services, slots, deadline, wanted))
    except TimeoutError:
        raise ApiError(504, "budget_exceeded", "The document could not be processed within the time budget.") from None

    if len(pages) > services.settings.max_pages:
        raise unprocessable(f"The document has more than {services.settings.max_pages} pages.", "too_many_pages")
    elapsed = int((time.perf_counter() - started) * 1000)
    for page in pages:
        page.duration_ms = page.duration_ms or elapsed
    return pages
