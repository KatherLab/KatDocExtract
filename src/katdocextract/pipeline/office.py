"""Structured extraction of office documents with Docling. Runs inside a worker process.

No rendering and no OCR happens here: text comes from the document structure. Embedded raster
images are returned separately so the caller can transcribe them and put the text where the
image was.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from typing import Any

IMAGE_TOKEN = "[[KATDOC_IMG:{}]]"  # noqa: S105 - placeholder, not a secret
IMAGE_TOKEN_RE = re.compile(r"\[\[KATDOC_IMG:(\d+)\]\]")

_PAGED = {"pptx", "odp"}
_SHEETS = {"xlsx", "ods"}
_FLOW = {"html", "epub"}  # one stream in document order; header/footer elements stay where they are


@dataclass(frozen=True)
class OfficeOptions:
    embedded_image_min_px: int = 300
    include_speaker_notes: bool = True
    max_sheet_cells: int = 5000
    table_html_for_spans: bool = True


@dataclass
class EmbeddedImage:
    png: bytes
    width: int
    height: int


@dataclass
class OfficePage:
    markdown: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class OfficeResult:
    pages: list[OfficePage]
    images: dict[int, EmbeddedImage] = field(default_factory=dict)


class OfficeParseError(Exception):
    """The document could not be parsed. Carries no document content."""


_converter: Any = None


def get_converter() -> Any:
    global _converter
    if _converter is None:
        import docling.backend.msword_backend as msword
        from docling.datamodel.backend_options import HTMLBackendOptions
        from docling.datamodel.base_models import InputFormat
        from docling.document_converter import DocumentConverter, HTMLFormatOption

        # Docling would otherwise shell out to LibreOffice (when installed) to rasterise DrawingML
        # shapes of every DOCX. We do not want hidden rendering; text boxes are read natively.
        if not hasattr(msword, "get_docx_to_pdf_converter"):
            raise RuntimeError("Docling internals changed: msword_backend.get_docx_to_pdf_converter is gone")
        msword.get_docx_to_pdf_converter = lambda: None

        _converter = DocumentConverter(
            allowed_formats=[
                InputFormat.DOCX,
                InputFormat.PPTX,
                InputFormat.XLSX,
                InputFormat.ODT,
                InputFormat.ODS,
                InputFormat.ODP,
                # Docling's defaults apply: no remote or local fetching, scripts and styles are dropped.
                InputFormat.HTML,
                InputFormat.EPUB,
            ],
            format_options={
                # The <title> element is metadata, not page content; as a heading it would double the <h1>.
                InputFormat.HTML: HTMLFormatOption(
                    backend_options=HTMLBackendOptions(add_title=False)  # type: ignore[call-arg]
                )
            },
        )
    return _converter


def warm_up() -> None:
    """Import Docling and build the converter so the first request does not pay for it."""
    get_converter()


def _has_spans(table: Any) -> bool:
    return any(c.row_span > 1 or c.col_span > 1 for c in table.data.table_cells)


def _serializer(
    doc: Any, opts: OfficeOptions, layers: set[Any], pages: set[int] | None = None, picture_text: bool = False
) -> Any:
    """`picture_text`: also emit text items that sit inside a picture (labels of a digital chart)."""
    from docling_core.transforms.serializer.common import create_ser_result
    from docling_core.transforms.serializer.markdown import (
        MarkdownDocSerializer,
        MarkdownParams,
        MarkdownPictureSerializer,
        MarkdownTableSerializer,
    )

    class TableSerializer(MarkdownTableSerializer):
        def serialize(self, *, item: Any, doc_serializer: Any, doc: Any, **kwargs: Any) -> Any:
            # GFM cannot express merged cells (Docling repeats the text in every spanned column),
            # so those tables are emitted as HTML.
            if item.self_ref in doc_serializer.get_excluded_refs(**kwargs):  # e.g. not on the requested page
                return create_ser_result()
            if opts.table_html_for_spans and not kwargs.get("_nested_in_table") and _has_spans(item):
                return create_ser_result(text=item.export_to_html(doc=doc, add_caption=True), span_source=item)
            return super().serialize(item=item, doc_serializer=doc_serializer, doc=doc, **kwargs)

    class PictureSerializer(MarkdownPictureSerializer):
        def serialize(self, *, item: Any, doc_serializer: Any, doc: Any, **kwargs: Any) -> Any:
            index = int(item.self_ref.rsplit("/", 1)[1])
            kwargs = {**kwargs, "image_placeholder": IMAGE_TOKEN.format(index)}
            result = super().serialize(item=item, doc_serializer=doc_serializer, doc=doc, **kwargs)
            if not picture_text or not result.text:
                return result
            # Docling keeps text found inside a picture region as its children and does not print it.
            inner = [doc_serializer.serialize(item=child.resolve(doc)).text.strip() for child in item.children]
            text = "\n\n".join([result.text, *(t for t in inner if t)])
            return create_ser_result(text=text, span_source=item)

    return MarkdownDocSerializer(
        doc=doc,
        table_serializer=TableSerializer(),
        picture_serializer=PictureSerializer(),
        params=MarkdownParams(
            layers=layers,
            pages=pages,
            # The output is read by language models, not rendered: keep the characters as written.
            escape_underscores=False,
            escape_html=False,
        ),
    )


def may_hold_text(size: tuple[int, int], min_px: int) -> bool:
    """Is an embedded picture big enough to be worth reading?

    Logos, icons and rules are not. The pixel count decides, not the shorter side alone: a
    screenshot of three table rows is a wide strip, and dropping it would lose content.
    """
    width, height = size
    return width * height >= min_px * min_px and min(width, height) >= min_px // 3


def _collect_images(doc: Any, markdown_pages: list[OfficePage], opts: OfficeOptions) -> dict[int, EmbeddedImage]:
    """Extract every referenced picture that is large enough to plausibly contain text."""
    images: dict[int, EmbeddedImage] = {}
    wanted = {int(m) for page in markdown_pages for m in IMAGE_TOKEN_RE.findall(page.markdown)}
    for index in sorted(wanted):
        try:
            pil = doc.pictures[index].get_image(doc)
        except Exception:  # damaged image part: treated like a missing image
            pil = None
        if pil is None or not may_hold_text(pil.size, opts.embedded_image_min_px):
            continue
        buf = io.BytesIO()
        pil.convert("RGB").save(buf, "PNG")
        images[index] = EmbeddedImage(buf.getvalue(), pil.size[0], pil.size[1])
    return images


def _furniture(doc: Any, opts: OfficeOptions) -> tuple[str, str]:
    """Page headers and footers. Docling appends them after the body; a letterhead belongs on top.

    Docling's DOCX/ODT backends wrap them in furniture groups named "page header" / "page footer".
    """
    from docling_core.types.doc import ContentLayer, GroupItem

    ser = _serializer(doc, opts, {ContentLayer.FURNITURE})
    top: list[str] = []
    bottom: list[str] = []
    covered: set[str] = set()
    for item, _level in doc.iterate_items(included_content_layers={ContentLayer.FURNITURE}, with_groups=True):
        parent_ref = item.parent.cref if item.parent is not None else None
        if parent_ref in covered:  # nested in something already emitted
            covered.add(item.self_ref)
            continue
        covered.add(item.self_ref)
        text = ser.serialize(item=item).text.strip()
        if not text:
            continue
        is_footer = isinstance(item, GroupItem) and "footer" in (item.name or "").lower()
        target = bottom if is_footer else top
        if text not in target:  # the same header repeats per section
            target.append(text)
    return "\n\n".join(top), "\n\n".join(bottom)


def _truncate_sheet(doc: Any, page_no: int, limit: int) -> tuple[int, int] | None:
    """Cut the tables of one sheet down to `limit` cells in total. Returns (kept, total) rows if cut."""
    from docling_core.types.doc import TableData, TableItem

    budget = limit
    kept_rows = total_rows = 0
    truncated = False
    for item, _ in doc.iterate_items(page_no=page_no):
        if not isinstance(item, TableItem):
            continue
        rows, cols = item.data.num_rows, max(item.data.num_cols, 1)
        total_rows += rows
        keep = min(rows, budget // cols)
        budget -= keep * cols
        kept_rows += keep
        if keep < rows:
            truncated = True
            cells = [c for c in item.data.table_cells if c.end_row_offset_idx <= keep]
            item.data = TableData(table_cells=cells, num_rows=keep, num_cols=item.data.num_cols)
    return (kept_rows, total_rows) if truncated else None


def _uncached_formulas(data: bytes) -> int:
    """Count formula cells without a stored result: those would silently come out empty."""
    import openpyxl  # type: ignore[import-untyped]

    try:
        formulas = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
        values = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return 0
    missing = 0
    try:
        for ws_f in formulas.worksheets:
            ws_v = values[ws_f.title]
            for row_f, row_v in zip(ws_f.iter_rows(), ws_v.iter_rows(), strict=False):
                for cell_f, cell_v in zip(row_f, row_v, strict=False):
                    if cell_f.data_type == "f" and cell_v.value is None:
                        missing += 1
    finally:
        formulas.close()
        values.close()
    return missing


def _sheet_pages(doc: Any, data: bytes, kind: str, opts: OfficeOptions) -> list[OfficePage]:
    from docling_core.types.doc import ContentLayer, GroupLabel

    names = [g.name for g in doc.groups if g.label == GroupLabel.SHEET]
    warnings: list[str] = []
    parts: list[str] = []
    for position, page_no in enumerate(sorted(doc.pages)):
        name = names[position] if position < len(names) else str(page_no)
        cut = _truncate_sheet(doc, page_no, opts.max_sheet_cells)
        body = _serializer(doc, opts, {ContentLayer.BODY}, {page_no}).serialize().text.strip()
        section = f"## Blatt: {name}"
        if body:
            section += f"\n\n{body}"
        if cut is not None:
            section += (
                f"\n\n> **Hinweis:** Blatt gekürzt. {cut[0]} von {cut[1]} Zeilen ausgegeben "
                f"(Limit {opts.max_sheet_cells} Zellen)."
            )
            warnings.append("sheet_truncated")
        parts.append(section)
    if kind == "xlsx" and _uncached_formulas(data):
        warnings.append("formula_without_cached_value")
    # One "page" for the whole workbook, one section per sheet.
    return [OfficePage("\n\n".join(parts), sorted(set(warnings)))]


def _slide_pages(doc: Any, opts: OfficeOptions, layers: set[Any]) -> list[OfficePage]:
    """One page per slide. PPTX slides carry page numbers; ODP slides are top-level groups instead."""
    from docling_core.types.doc import GroupItem

    if doc.pages:
        return [OfficePage(_serializer(doc, opts, layers, {no}).serialize().text.strip()) for no in sorted(doc.pages)]
    ser = _serializer(doc, opts, layers)
    slides = [child.resolve(doc) for child in doc.body.children]
    pages = [OfficePage(ser.serialize(item=slide).text.strip()) for slide in slides if isinstance(slide, GroupItem)]
    # Unknown structure: never drop content, fall back to a single page.
    if len(pages) != len(slides) or not pages:
        return [OfficePage(ser.serialize().text.strip())]
    return pages


def convert_office(data: bytes, kind: str, opts: OfficeOptions) -> OfficeResult:
    """Convert DOCX/PPTX/XLSX/ODT/ODP/ODS bytes. `kind` is the detected type, never a client claim."""
    from docling.datamodel.base_models import ConversionStatus, DocumentStream
    from docling_core.types.doc import ContentLayer

    try:
        # A neutral stream name: the real file name never reaches Docling or its logs.
        result = get_converter().convert(
            DocumentStream(name=f"document.{kind}", stream=io.BytesIO(data)), raises_on_error=False
        )
    except Exception as exc:
        raise OfficeParseError(type(exc).__name__) from None
    if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        raise OfficeParseError(str(result.status))
    doc = result.document
    partial = ["partial_conversion"] if result.status is ConversionStatus.PARTIAL_SUCCESS else []

    if kind in _SHEETS:
        pages = _sheet_pages(doc, data, kind, opts)
    elif kind in _PAGED:
        layers = {ContentLayer.BODY, ContentLayer.FURNITURE}
        if opts.include_speaker_notes:
            layers.add(ContentLayer.NOTES)
        pages = _slide_pages(doc, opts, layers)
    elif kind in _FLOW:
        layers = {ContentLayer.BODY, ContentLayer.FURNITURE}
        pages = [OfficePage(_serializer(doc, opts, layers).serialize().text.strip())]
    else:
        body = _serializer(doc, opts, {ContentLayer.BODY}).serialize().text.strip()
        top, bottom = _furniture(doc, opts)
        pages = [OfficePage("\n\n".join(part for part in (top, body, bottom) if part))]

    for page in pages:
        page.warnings.extend(partial)
    return OfficeResult(pages=pages, images=_collect_images(doc, pages, opts))
