"""Raster images: every frame is read by the VLM."""

from __future__ import annotations

import asyncio
import time

from katdocextract import imaging
from katdocextract.errors import ApiError
from katdocextract.pipeline.base import FAILED_PAGE_MARKER, PageResult
from katdocextract.services import Services
from katdocextract.vlm.client import VlmError


def require_vlm(services: Services) -> None:
    if not services.vlm.configured:
        raise ApiError(503, "vlm_unavailable", "No vision model is configured (VLM_BASE_URL, VLM_MODEL).")


async def transcribe_frame(
    frame: imaging.Frame, index: int, services: Services, slots: asyncio.Semaphore, orient: bool = False
) -> PageResult:
    started = time.perf_counter()
    page = PageResult(index=index, markdown="", method="vlm", dpi=frame.dpi or 72)
    page.width, page.height = frame.image.size
    try:
        image = frame.image
        if orient:
            image = await services.transcriber.upright(image, slots, index)
        result = await services.transcriber.transcribe(image, frame.photo, slots, index)
        page.markdown, page.warnings = result.text, result.warnings
    except VlmError as exc:
        page.markdown, page.failed = FAILED_PAGE_MARKER, True
        page.warnings = [f"page_failed:{exc.reason}"]
    page.duration_ms = int((time.perf_counter() - started) * 1000)
    return page


async def extract_image(data: bytes, services: Services, slots: asyncio.Semaphore) -> list[PageResult]:
    require_vlm(services)
    frames = await asyncio.to_thread(imaging.load_frames, data, services.settings.max_pages)
    orient = services.settings.orientation_detection
    return list(
        await asyncio.gather(
            *(transcribe_frame(f, i, services, slots, orient=orient and f.scan) for i, f in enumerate(frames))
        )
    )
