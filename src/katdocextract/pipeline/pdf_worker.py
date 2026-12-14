"""PDF inspection, rendering and structured extraction. Everything here runs in a worker process.

pdfium is not thread-safe and parses untrusted input, so it never runs in the API process: a PDF
that crashes the parser takes down one worker, not the service.
"""

from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Literal

from katdocextract.pipeline.office import IMAGE_TOKEN_RE, EmbeddedImage, OfficeOptions, _serializer, may_hold_text

PageKind = Literal["digital", "mixed", "form", "scanned", "scanned_with_ocr_layer", "garbled", "empty"]

# Starting points, to be calibrated with the eval set (milestone 6).
MIN_TEXT_CHARS = 20  # fewer visible characters than this: the page has no usable text layer
FULL_PAGE_IMAGE = 0.5  # share of the page covered by raster images that makes it "a scan"
INVISIBLE_SHARE = 0.5  # share of text objects in render mode 3 (scanner OCR layer)
GARBLED_BAD_CHARS = 0.05  # share of replacement / private-use / unmapped characters
GARBLED_VOWELLESS_WORDS = 0.4  # share of Latin words (4+ letters) without any vowel
GARBLED_LETTER_SHARE = 0.5  # letters and digits among the non-filler characters

_LATIN_WORD = re.compile(r"[A-Za-zÄÖÜäöüß]{4,}")
_VOWEL = re.compile(r"[aeiouyäöüAEIOUYÄÖÜ]")
_FILLER = set("._-–—…·•|:=*#/\\()[]")
_TAG = re.compile(r"</?[a-zA-Z][^<>]*>")


@dataclass(frozen=True)
class PdfOptions:
    render_dpi: int = 200
    max_image_edge_px: int = 2048
    embedded_image_min_px: int = 300
    table_html_for_spans: bool = True
    device: str = "cpu"
    threads: int = 4
    artifacts_path: str = ""


@dataclass
class PageInfo:
    index: int
    kind: PageKind
    alnum: int  # letters and digits in the text layer, the yardstick for the coverage check
    width: float = 0.0  # points, as displayed (after /Rotate)
    height: float = 0.0
    form_fields: int = 0  # filled form fields and free-text annotations (not part of the text layer)
    # What the classification was based on. Numbers only; reported by the eval to calibrate the thresholds.
    visible: int = 0  # non-space characters in the text layer
    image_share: float = 0.0  # share of the page area covered by raster images
    invisible_share: float = 0.0  # share of text objects drawn invisibly


@dataclass
class Rendered:
    index: int
    width: int
    height: int
    dpi: int
    rgb: bytes


@dataclass
class DoclingPage:
    markdown: str
    alnum: int
    images: dict[int, EmbeddedImage] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class PdfError(Exception):
    """`reason` is "encrypted" or "damaged". Carries no document content."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def count_alnum(text: str) -> int:
    return sum(1 for c in text if c.isalnum())


def markdown_alnum(markdown: str) -> int:
    return count_alnum(IMAGE_TOKEN_RE.sub("", _TAG.sub("", markdown)))


def _open(data: bytes) -> Any:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
        if pdf.get_formtype():
            pdf.init_forms()  # must happen before any page is loaded, or form fields do not render
        return pdf
    except pdfium.PdfiumError as exc:
        encrypted = getattr(exc, "err_code", None) == pdfium.raw.FPDF_ERR_PASSWORD or "password" in str(exc).lower()
        raise PdfError("encrypted" if encrypted else "damaged") from None


def is_garbled(text: str, map_errors: int = 0) -> bool:
    """A text layer that exists but cannot be trusted: broken encoding or glyph soup."""
    chars = [c for c in text if not c.isspace()]
    if len(chars) < MIN_TEXT_CHARS:
        return False
    bad = sum(1 for c in chars if c == "�" or unicodedata.category(c) in ("Co", "Cn", "Cc", "Cs"))
    if max(bad, map_errors) / len(chars) > GARBLED_BAD_CHARS:
        return True
    words = _LATIN_WORD.findall(text)
    if len(words) >= 20 and sum(1 for w in words if not _VOWEL.search(w)) / len(words) > GARBLED_VOWELLESS_WORDS:
        return True
    content = [c for c in chars if c not in _FILLER]  # dotted lines and rules of forms are not garbage
    return len(content) >= MIN_TEXT_CHARS and sum(1 for c in content if c.isalnum()) / len(content) < (
        GARBLED_LETTER_SHARE
    )


def _form_fields(pdf: Any, page: Any) -> int:
    """Filled form fields and free-text annotations: visible content that is not in the text layer."""
    import ctypes

    from pypdfium2 import raw

    form = pdf.formenv.raw if getattr(pdf, "formenv", None) is not None else None
    count = 0
    for i in range(min(raw.FPDFPage_GetAnnotCount(page.raw), 2000)):
        annot = raw.FPDFPage_GetAnnot(page.raw, i)
        if not annot:
            continue
        try:
            subtype = raw.FPDFAnnot_GetSubtype(annot)
            if subtype == raw.FPDF_ANNOT_FREETEXT:
                count += 1
            elif subtype == raw.FPDF_ANNOT_WIDGET and form is not None:
                if raw.FPDFAnnot_IsChecked(form, annot):
                    count += 1
                    continue
                size = raw.FPDFAnnot_GetFormFieldValue(form, annot, None, 0)
                if size > 2:
                    buffer = ctypes.create_string_buffer(size)
                    raw.FPDFAnnot_GetFormFieldValue(
                        form, annot, ctypes.cast(buffer, ctypes.POINTER(raw.FPDF_WCHAR)), size
                    )
                    value = buffer.raw[: size - 2].decode("utf-16-le", errors="replace").strip()
                    if value and value != "Off":
                        count += 1
        finally:
            raw.FPDFPage_CloseAnnot(annot)
    return count


def _inspect_page(pdf: Any, index: int, opts: PdfOptions) -> PageInfo:
    from pypdfium2 import raw

    page = pdf[index]
    width, height = page.get_size()
    textpage = page.get_textpage()
    n_chars = textpage.count_chars()
    text = textpage.get_text_range() if n_chars else ""  # not _bounded: that misses text on rotated pages
    visible = sum(1 for c in text if not c.isspace())
    has_map_error = getattr(raw, "FPDFText_HasUnicodeMapError", None)
    map_errors = (
        sum(1 for i in range(min(n_chars, 5000)) if has_map_error(textpage.raw, i) == 1) if has_map_error else 0
    )

    image_area = 0.0
    big_images = 0
    objects = 0
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
        objects += 1
        left, bottom, right, top = obj.get_bounds()
        image_area += max(0.0, right - left) * max(0.0, top - bottom)
        try:
            if may_hold_text(obj.get_px_size(), opts.embedded_image_min_px):
                big_images += 1
        except Exception:  # noqa: S110 - an image without readable metadata simply does not count as large
            pass
    image_share = min(1.0, image_area / max(1.0, width * height))

    invisible = total = 0
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_TEXT], max_depth=4):
        total += 1
        invisible += raw.FPDFTextObj_GetTextRenderMode(obj.raw) == raw.FPDF_TEXTRENDERMODE_INVISIBLE
        if total >= 5000:
            break
    objects += total

    kind: PageKind
    fields = _form_fields(pdf, page)
    if visible < MIN_TEXT_CHARS:
        # Vector-only pages (text converted to outlines) land here too: only pixels can be read.
        has_anything = objects or fields or raw.FPDFPage_CountObjects(page.raw)
        kind = "scanned" if has_anything else "empty"
    elif total and invisible / total >= INVISIBLE_SHARE and image_share >= FULL_PAGE_IMAGE:
        kind = "scanned_with_ocr_layer"
    elif is_garbled(text, map_errors):
        kind = "garbled"
    elif fields:
        # Field values are drawn on top of the page: the text layer has the labels but not the answers.
        kind = "form"
    elif big_images:
        kind = "mixed"
    else:
        kind = "digital"
    return PageInfo(
        index,
        kind,
        count_alnum(text),
        width,
        height,
        form_fields=fields,
        visible=visible,
        image_share=round(image_share, 3),
        invisible_share=round(invisible / total, 3) if total else 0.0,
    )


def inspect_pdf(data: bytes, opts: PdfOptions, max_pages: int) -> list[PageInfo]:
    """Classify every page. Raises PdfError for encrypted or damaged files."""
    pdf = _open(data)
    try:
        count = len(pdf)
        if count > max_pages:
            return [PageInfo(i, "empty", 0) for i in range(count)]  # the caller rejects it by count
        return [_inspect_page(pdf, i, opts) for i in range(count)]
    except PdfError:
        raise
    except Exception:
        raise PdfError("damaged") from None
    finally:
        pdf.close()


def render_pages(data: bytes, indices: list[int], opts: PdfOptions) -> list[Rendered]:
    """Rasterise pages for the vision model: /Rotate applied, annotations and form fields drawn."""
    from katdocextract.imaging import TILE_ASPECT

    pdf = _open(data)
    try:
        out = []
        for index in indices:
            page = pdf[index]
            width, height = page.get_size()
            long_edge, short_edge = max(width, height), max(1.0, min(width, height))
            # Normal pages are sent whole, so more pixels than the model's limit are wasted. Very long
            # pages are cut into tiles later; each tile gets the full limit.
            cap = opts.max_image_edge_px / (short_edge * 1.6 if long_edge / short_edge > TILE_ASPECT else long_edge)
            scale = min(opts.render_dpi / 72, cap)
            image = page.render(scale=scale, may_draw_forms=True).to_pil().convert("RGB")
            out.append(Rendered(index, image.width, image.height, round(scale * 72), image.tobytes()))
        return out
    finally:
        pdf.close()


def flatten_forms(data: bytes, indices: list[int]) -> bytes:
    """Burn form field values and annotations into the page content so they become part of the text layer."""
    import pypdfium2 as pdfium

    pdf = _open(data)
    try:
        for index in indices:
            page = pdf[index]
            if pdfium.raw.FPDFPage_Flatten(page.raw, pdfium.raw.FLAT_NORMALDISPLAY) == pdfium.raw.FLATTEN_FAIL:
                raise PdfError("damaged")
        buffer = io.BytesIO()
        pdf.save(buffer)
        return buffer.getvalue()
    finally:
        pdf.close()


_converters: dict[PdfOptions, Any] = {}


def get_converter(opts: PdfOptions) -> Any:
    key = PdfOptions(device=opts.device, threads=opts.threads, artifacts_path=opts.artifacts_path)
    if key not in _converters:
        from pathlib import Path

        from docling.datamodel.accelerator_options import AcceleratorOptions
        from docling.datamodel.backend_options import PdfBackendOptions
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pipeline = PdfPipelineOptions(
            do_ocr=False,  # pixels are read by the vision model, never by a second OCR engine
            do_table_structure=True,
            # Classic TableFormer on purpose: TableFormerV2 (Docling 2.158.0) lost and duplicated cells
            # on plain ruled tables in our tests. See docs/pdf-notes.md.
            artifacts_path=Path(opts.artifacts_path) if opts.artifacts_path else None,
            accelerator_options=AcceleratorOptions(device=opts.device, num_threads=opts.threads),
            enable_remote_services=False,
        )
        converter = DocumentConverter(
            allowed_formats=[InputFormat.PDF],
            format_options={
                InputFormat.PDF: PdfFormatOption(
                    pipeline_options=pipeline,
                    # Keep characters as they are in the file ("–" stays "–", ligatures are not rewritten).
                    backend_options=PdfBackendOptions(do_char_normalization=False),  # type: ignore[call-arg]
                )
            },
        )
        converter.initialize_pipeline(InputFormat.PDF)
        _converters[key] = converter
    return _converters[key]


def warm_up(opts: PdfOptions) -> None:
    import pypdfium2  # noqa: F401

    get_converter(opts)


def _page_images(
    pdf: Any, index: int, opts: PdfOptions
) -> list[tuple[tuple[float, float, float, float], EmbeddedImage]]:
    """Raster images of a page that are large enough to contain text, with their position."""
    from pypdfium2 import raw

    page = pdf[index]
    found = []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4):
        try:
            if not may_hold_text(obj.get_px_size(), opts.embedded_image_min_px):
                continue
            try:
                bitmap = obj.get_bitmap(render=True)  # applies rotation, flips and masks
            except Exception:
                bitmap = obj.get_bitmap(render=False)
            image = bitmap.to_pil().convert("RGB")
        except Exception:  # noqa: S112 - an unreadable image object is skipped like a missing one
            continue
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        found.append((obj.get_bounds(), EmbeddedImage(buffer.getvalue(), image.width, image.height)))
    return found


def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    """Intersection over the smaller area. Boxes are (left, bottom, right, top)."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return width * height / smaller if smaller > 0 else 0.0


def _bbox(item: Any, page_no: int, page_height: float) -> tuple[float, float, float, float] | None:
    for prov in getattr(item, "prov", None) or []:
        if prov.page_no == page_no:
            box = prov.bbox.to_bottom_left_origin(page_height)
            return (box.l, box.b, box.r, box.t)
    return None


def _place_images(doc: Any, page_no: int, images: list[Any]) -> dict[int, EmbeddedImage]:
    """Attach every raster image to a picture item so the serializer emits its token in reading order."""
    from docling_core.types.doc import BoundingBox, CoordOrigin, PictureItem, ProvenanceItem

    page_height = doc.pages[page_no].size.height
    placed: dict[int, EmbeddedImage] = {}
    pictures = [
        (int(p.self_ref.rsplit("/", 1)[1]), _bbox(p, page_no, page_height))
        for p in doc.pictures
        if any(prov.page_no == page_no for prov in p.prov)
    ]
    for bounds, image in images:
        match = next(
            (i for i, box in pictures if i not in placed and box is not None and _overlap(bounds, box) >= 0.5), None
        )
        if match is not None:
            placed[match] = image
            continue
        # The layout model saw no picture here: add one after the last item that starts above the image.
        siblings = [
            (item, box)
            for item, _level in doc.iterate_items(page_no=page_no)
            if not isinstance(item, PictureItem) and (box := _bbox(item, page_no, page_height))
        ]
        prov = ProvenanceItem(
            page_no=page_no,
            bbox=BoundingBox(l=bounds[0], b=bounds[1], r=bounds[2], t=bounds[3], coord_origin=CoordOrigin.BOTTOMLEFT),
            charspan=(0, 0),
        )
        above = [item for item, box in siblings if box[3] >= bounds[3]]
        if above:
            picture = doc.insert_picture(sibling=above[-1], prov=prov, after=True)
        elif siblings:
            picture = doc.insert_picture(sibling=siblings[0][0], prov=prov, after=False)
        else:
            picture = doc.add_picture(prov=prov)
        placed[int(picture.self_ref.rsplit("/", 1)[1])] = image
    return placed


def _page_markdown(doc: Any, page_no: int, opts: PdfOptions) -> str:
    from docling_core.types.doc import ContentLayer, DocItemLabel

    office = OfficeOptions(table_html_for_spans=opts.table_html_for_spans)
    body = _serializer(doc, office, {ContentLayer.BODY}, {page_no}, picture_text=True).serialize().text.strip()
    # Running headers go on top and footers below, so they never cut through the body text.
    furniture = _serializer(doc, office, {ContentLayer.FURNITURE}, {page_no})
    page_height = doc.pages[page_no].size.height
    top: list[str] = []
    bottom: list[str] = []
    for item, _level in doc.iterate_items(page_no=page_no, included_content_layers={ContentLayer.FURNITURE}):
        text = furniture.serialize(item=item).text.strip()
        if not text:
            continue
        box = _bbox(item, page_no, page_height)
        label = getattr(item, "label", None)
        is_footer = label == DocItemLabel.PAGE_FOOTER or (
            label != DocItemLabel.PAGE_HEADER and box is not None and (box[1] + box[3]) / 2 < page_height / 2
        )
        (bottom if is_footer else top).append(text)
    return "\n\n".join(part for part in ("\n\n".join(top), body, "\n\n".join(bottom)) if part)


def convert_pages(
    data: bytes, first: int, last: int, mixed: list[int], forms: list[int], opts: PdfOptions
) -> dict[int, DoclingPage]:
    """Structured extraction of the pages `first..last` (0-based, inclusive) from the text layer.

    A page missing from the result could not be converted. `mixed` pages get their raster images
    back for transcription; pages in `forms` have their field values burnt in first.
    """
    from docling.datamodel.base_models import ConversionStatus, DocumentStream

    if forms:
        data = flatten_forms(data, forms)
    try:
        result = get_converter(opts).convert(
            DocumentStream(name="document.pdf", stream=io.BytesIO(data)),
            page_range=(first + 1, last + 1),
            raises_on_error=False,
        )
    except Exception:
        return {}
    if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        return {}
    doc = result.document

    pdf = _open(data) if mixed else None
    try:
        pages: dict[int, DoclingPage] = {}
        for index in range(first, last + 1):
            page_no = index + 1
            if page_no not in doc.pages:
                continue
            images: dict[int, EmbeddedImage] = {}
            warnings: list[str] = []
            if pdf is not None and index in mixed:
                try:
                    images = _place_images(doc, page_no, _page_images(pdf, index, opts))
                except Exception:
                    warnings.append("embedded_image_not_transcribed")
            markdown = _page_markdown(doc, page_no, opts)
            pages[index] = DoclingPage(markdown, markdown_alnum(markdown), images, warnings)
        return pages
    finally:
        if pdf is not None:
            pdf.close()
