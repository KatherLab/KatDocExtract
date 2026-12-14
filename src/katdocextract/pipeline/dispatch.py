from __future__ import annotations

import time

from katdocextract.detect import Detected, DocType
from katdocextract.errors import unprocessable, unsupported_type
from katdocextract.libreoffice import TARGETS
from katdocextract.pipeline.base import PageResult
from katdocextract.pipeline.office import (
    IMAGE_TOKEN_RE,
    OfficeOptions,
    OfficeParseError,
    OfficeResult,
    convert_office,
)
from katdocextract.pipeline.text import extract_text
from katdocextract.services import Services

_PASSTHROUGH = {DocType.TEXT, DocType.MARKDOWN, DocType.JSON, DocType.XML}
_OFFICE = {DocType.DOCX, DocType.PPTX, DocType.XLSX, DocType.ODT, DocType.ODS, DocType.ODP}
_LEGACY = {DocType.DOC, DocType.PPT, DocType.XLS, DocType.RTF}

IMAGE_NOT_TRANSCRIBED = "[Bild: Text nicht transkribiert]"


def _resolve_images(result: OfficeResult) -> list[PageResult]:
    """Replace image tokens. Until the VLM stage exists, large images become a visible marker."""
    pages = []
    for index, page in enumerate(result.pages):
        warnings = list(page.warnings)

        def replace(match: object, warnings: list[str] = warnings) -> str:
            if int(match.group(1)) not in result.images:  # type: ignore[attr-defined]
                return ""  # small image (logo, icon): skipped
            if "embedded_image_not_transcribed" not in warnings:
                warnings.append("embedded_image_not_transcribed")
            return IMAGE_NOT_TRANSCRIBED

        markdown = IMAGE_TOKEN_RE.sub(replace, page.markdown)
        markdown = "\n\n".join(part for part in (p.strip("\n") for p in markdown.split("\n\n")) if part.strip())
        pages.append(PageResult(index=index, markdown=markdown, method="docling", warnings=warnings))
    return pages


async def _office(data: bytes, kind: str, services: Services) -> list[PageResult]:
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
    return _resolve_images(result)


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

    if kind in _PASSTHROUGH:
        pages = extract_text(data, detected)
    elif kind in _OFFICE:
        pages = await _office(data, kind.value, services)
    elif kind in _LEGACY:
        assert kind.value in TARGETS
        converted, new_kind = await services.libreoffice.convert(data, kind.value)
        pages = await _office(converted, new_kind, services)
    else:
        raise unsupported_type(f"File type '{kind.value}' is not supported yet.")

    if len(pages) > services.settings.max_pages:
        raise unprocessable(f"The document has more than {services.settings.max_pages} pages.", "too_many_pages")
    elapsed = int((time.perf_counter() - started) * 1000)
    for page in pages:
        page.duration_ms = page.duration_ms or elapsed
    return pages
