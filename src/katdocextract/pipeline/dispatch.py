from __future__ import annotations

import time

from katdocextract.config import Settings
from katdocextract.detect import Detected, DocType
from katdocextract.errors import ApiError, unprocessable, unsupported_type
from katdocextract.pipeline.base import PageResult
from katdocextract.pipeline.text import extract_text

_PASSTHROUGH = {DocType.TEXT, DocType.MARKDOWN, DocType.JSON, DocType.XML}


async def extract(data: bytes, detected: Detected, settings: Settings) -> list[PageResult]:
    """Turn one document into pages. Raises ApiError for whole-document failures."""
    started = time.perf_counter()
    if detected.type is DocType.EMPTY:
        raise unprocessable("The document is empty.")
    if detected.type is DocType.UNKNOWN:
        raise unsupported_type("Unsupported or unrecognised file type.")
    if detected.type is DocType.ZIP:
        raise unsupported_type("ZIP archives are not supported.")
    if detected.type in _PASSTHROUGH:
        pages = extract_text(data, detected)
    else:
        raise ApiError(415, "unsupported_type", f"File type '{detected.type.value}' is not supported yet.")
    elapsed = int((time.perf_counter() - started) * 1000)
    for page in pages:
        page.duration_ms = page.duration_ms or elapsed
    return pages
