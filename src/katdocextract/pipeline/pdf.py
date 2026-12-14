"""PDF pipeline: classify every page, read text layers with Docling and pixels with the vision model.

Both kinds of work run in parallel and share one time budget. A page that cannot be finished is
marked, never silently dropped.
"""

from __future__ import annotations

import asyncio
import math
import time

from PIL import Image

from katdocextract import imaging
from katdocextract.errors import ApiError, unprocessable
from katdocextract.logging import log
from katdocextract.pipeline import embedded
from katdocextract.pipeline.base import FAILED_PAGE_MARKER, Method, PageResult
from katdocextract.pipeline.images import require_vlm, transcribe_frame
from katdocextract.pipeline.pdf_worker import (
    DoclingPage,
    PageInfo,
    PdfError,
    PdfOptions,
    Rendered,
    convert_pages,
    inspect_pdf,
    render_pages,
)
from katdocextract.services import Services

RENDER_CHUNK = 4  # pages rasterised per worker job
MAX_DOCLING_CHUNK = 16  # pages per Docling job: bounds memory and what one failure can take down
_VLM_KINDS = {"scanned", "scanned_with_ocr_layer", "garbled", "form"}


def pdf_options(services: Services) -> PdfOptions:
    s = services.settings
    return PdfOptions(
        render_dpi=s.render_dpi,
        max_image_edge_px=services.vlm.profile.max_image_edge_px,
        embedded_image_min_px=s.embedded_image_min_px,
        table_html_for_spans=s.table_html_for_spans,
        device=s.docling_device,
        threads=s.docling_threads_effective,
        artifacts_path=str(s.docling_artifacts_path or ""),
    )


def _runs(infos: list[PageInfo], size: int) -> list[list[PageInfo]]:
    """Split into chunks of consecutive pages (Docling's page_range is contiguous)."""
    chunks: list[list[PageInfo]] = []
    for info in infos:
        if chunks and chunks[-1][-1].index == info.index - 1 and len(chunks[-1]) < size:
            chunks[-1].append(info)
        else:
            chunks.append([info])
    return chunks


class _PdfRun:
    def __init__(self, data: bytes, services: Services, slots: asyncio.Semaphore, deadline: float) -> None:
        self.data = data
        self.services = services
        self.settings = services.settings
        self.slots = slots
        self.deadline = deadline
        self.opts = pdf_options(services)
        self.has_vlm = services.vlm.configured
        self.results: dict[int, PageResult] = {}
        self.notes: dict[int, list[str]] = {}
        self.images: embedded.ImageCache = {}
        self.started = time.perf_counter()
        # Rendered pages wait in memory for a model slot; this bounds how many do.
        self.window = asyncio.Semaphore(max(1, math.ceil(2 * self.settings.vlm_request_concurrency / RENDER_CHUNK)))

    def _size(self, info: PageInfo) -> tuple[int, int, int]:
        dpi = self.settings.render_dpi
        return dpi, round(info.width * dpi / 72), round(info.height * dpi / 72)

    def _put(self, info: PageInfo, markdown: str, method: Method, warnings: list[str], failed: bool = False) -> None:
        dpi, width, height = self._size(info)
        self.results[info.index] = PageResult(
            index=info.index,
            markdown=markdown,
            method=method,
            warnings=[*self.notes.get(info.index, []), *warnings],
            duration_ms=int((time.perf_counter() - self.started) * 1000),
            dpi=dpi,
            width=width,
            height=height,
            failed=failed,
        )

    def _fail(self, info: PageInfo, reason: str) -> None:
        self._put(info, FAILED_PAGE_MARKER, "none", [f"page_failed:{reason}"], failed=True)

    async def execute(self, selected: list[PageInfo]) -> list[PageResult]:
        s = self.settings
        text_pages: list[PageInfo] = []
        pixel_pages: list[PageInfo] = []
        for info in selected:
            if info.kind == "empty":
                self._put(info, "", "none", [])
            elif info.kind in ("digital", "mixed"):
                text_pages.append(info)
            elif info.kind == "scanned_with_ocr_layer" and (s.trust_scanner_ocr_layer or not self.has_vlm):
                self.notes[info.index] = [
                    "scanner_ocr_layer_used" if self.has_vlm else "vlm_unavailable_used_ocr_layer"
                ]
                text_pages.append(info)
            elif info.kind == "form" and not self.has_vlm:
                self.notes[info.index] = ["vlm_unavailable_form_from_text_layer"]
                text_pages.append(info)
            elif self.has_vlm:
                pixel_pages.append(info)
            else:
                self._fail(info, "vlm_unavailable")
        if not self.has_vlm and not text_pages and any(i.kind in _VLM_KINDS for i in selected):
            require_vlm(self.services)

        chunk = min(MAX_DOCLING_CHUNK, max(2, math.ceil(len(text_pages) / max(1, s.docling_workers))))
        tasks = [asyncio.ensure_future(self._text_chunk(c)) for c in _runs(text_pages, chunk)]
        tasks += [
            asyncio.ensure_future(self._pixel_chunk(pixel_pages[i : i + RENDER_CHUNK], []))
            for i in range(0, len(pixel_pages), RENDER_CHUNK)
        ]
        late = False
        if tasks:
            remaining = max(0.0, self.deadline - asyncio.get_running_loop().time())
            done, pending = await asyncio.wait(tasks, timeout=remaining)
            late = bool(pending)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                error = task.exception()
                if isinstance(error, ApiError) and error.status == 429:
                    raise error
                if error is not None:
                    log.error("pdf_task_failed", extra={"error_class": type(error).__name__})
        for info in selected:
            if info.index not in self.results:
                self._fail(info, "budget_exceeded" if late else "internal")
        if late:
            log.warning("budget_exceeded", extra={"pages": len(selected), "budget_s": s.request_budget_s})
            if all(page.failed for page in self.results.values()):
                raise ApiError(504, "budget_exceeded", "The document could not be processed within the time budget.")
        return [self.results[info.index] for info in selected]

    async def _text_chunk(self, chunk: list[PageInfo]) -> None:
        mixed = [i.index for i in chunk if i.kind == "mixed"]
        forms = [i.index for i in chunk if i.kind == "form"]
        try:
            pages: dict[int, DoclingPage] = await self.services.pool.run(
                convert_pages, self.data, chunk[0].index, chunk[-1].index, mixed, forms, self.opts
            )
        except ApiError as exc:
            if exc.status == 429:
                raise
            pages = {}
        fallback: list[PageInfo] = []
        for info in chunk:
            page = pages.get(info.index)
            covered = page is not None and (
                info.kind == "form" or page.alnum >= self.settings.pdf_min_text_coverage * info.alnum
            )
            if page is not None and (covered or not self.has_vlm):
                await self._text_page(info, page, [] if covered else ["text_coverage_low"])
            elif self.has_vlm:
                # Docling lost text of this page: read the pixels instead and say so.
                reason = "docling_failed" if page is None else "text_coverage_low"
                self.services.transcriber.count_event(f"{reason}_used_vlm", info.index)
                self.notes.setdefault(info.index, []).append(f"{reason}_used_vlm")
                fallback.append(info)
            else:
                self._fail(info, "docling_failed")
        if fallback:
            await self._pixel_chunk(fallback, [])

    async def _text_page(self, info: PageInfo, page: DoclingPage, warnings: list[str]) -> None:
        [(markdown, warnings, used_vlm)] = await embedded.resolve(
            [(page.markdown, [*page.warnings, *warnings])], page.images, self.services, self.slots, self.images
        )
        self._put(info, markdown, "mixed" if used_vlm else "docling", warnings)

    async def _pixel_chunk(self, chunk: list[PageInfo], warnings: list[str]) -> None:
        by_index = {info.index: info for info in chunk}
        for start in range(0, len(chunk), RENDER_CHUNK):
            part = chunk[start : start + RENDER_CHUNK]
            async with self.window:
                try:
                    rendered: list[Rendered] = await self.services.pool.run(
                        render_pages, self.data, [i.index for i in part], self.opts
                    )
                except ApiError as exc:
                    if exc.status == 429:
                        raise
                    rendered = []
                except Exception:
                    rendered = []
                done = {r.index for r in rendered}
                for info in part:
                    if info.index not in done:
                        self._fail(info, "render_failed")
                await asyncio.gather(*(self._pixel_page(by_index[r.index], r) for r in rendered))

    async def _pixel_page(self, info: PageInfo, rendered: Rendered) -> None:
        image = Image.frombytes("RGB", (rendered.width, rendered.height), rendered.rgb)
        # Born-digital pages (forms, broken encodings) are upright as rendered; scans may not be.
        orient = self.settings.orientation_detection and info.kind not in ("form", "garbled")
        frame = imaging.Frame(image, False, rendered.dpi)
        page = await transcribe_frame(frame, info.index, self.services, self.slots, orient=orient)
        page.warnings = [*self.notes.get(info.index, []), *page.warnings]
        page.duration_ms = int((time.perf_counter() - self.started) * 1000)
        self.results[info.index] = page


async def extract_pdf(
    data: bytes, services: Services, slots: asyncio.Semaphore, deadline: float, wanted: set[int] | None = None
) -> list[PageResult]:
    s = services.settings
    try:
        infos: list[PageInfo] = await services.pool.run(inspect_pdf, data, pdf_options(services), s.max_pages)
    except PdfError as exc:
        if exc.reason == "encrypted":
            raise unprocessable("The PDF is password-protected.", "encrypted") from None
        raise unprocessable("The PDF is damaged or could not be parsed.") from None
    if not infos:
        raise unprocessable("The PDF has no pages.")
    if len(infos) > s.max_pages:
        raise unprocessable(f"The document has more than {s.max_pages} pages.", "too_many_pages")
    selected = [info for info in infos if wanted is None or info.index in wanted]
    pages = await _PdfRun(data, services, slots, deadline).execute(selected)
    kinds: dict[str, int] = {}
    for info in selected:
        kinds[info.kind] = kinds.get(info.kind, 0) + 1
    log.info("pdf_pages", extra={"page_kinds": kinds})
    services.metrics.pdf_kinds(kinds)
    return pages
