"""File type detection from content (magic bytes). Declared MIME types are never trusted.

The declared name/MIME is only used as a *hint* to tell text flavours apart (CSV vs. Markdown vs.
plain text), where the bytes alone cannot decide and a wrong guess is harmless.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from enum import StrEnum

import olefile  # type: ignore[import-untyped]
from charset_normalizer import from_bytes


class DocType(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    PPTX = "pptx"
    XLSX = "xlsx"
    DOC = "doc"
    PPT = "ppt"
    XLS = "xls"
    RTF = "rtf"
    ODT = "odt"
    ODS = "ods"
    ODP = "odp"
    ODG = "odg"
    EPUB = "epub"
    IMAGE = "image"
    EML = "eml"
    MSG = "msg"
    HTML = "html"
    MARKDOWN = "markdown"
    CSV = "csv"
    JSON = "json"
    XML = "xml"
    TEXT = "text"
    ZIP = "zip"
    EMPTY = "empty"
    UNKNOWN = "unknown"


# Small fixed label set for metrics and logs.
_LABELS = {
    DocType.PDF: "pdf",
    DocType.DOCX: "docx",
    DocType.PPTX: "pptx",
    DocType.XLSX: "xlsx",
    DocType.DOC: "legacy_office",
    DocType.PPT: "legacy_office",
    DocType.XLS: "legacy_office",
    DocType.RTF: "legacy_office",
    DocType.ODT: "odf",
    DocType.ODS: "odf",
    DocType.ODP: "odf",
    DocType.ODG: "odf",
    DocType.IMAGE: "image",
    DocType.EML: "email",
    DocType.MSG: "email",
    DocType.HTML: "html",
    DocType.MARKDOWN: "text",
    DocType.CSV: "text",
    DocType.JSON: "text",
    DocType.XML: "text",
    DocType.TEXT: "text",
}


@dataclass(frozen=True)
class Detected:
    type: DocType
    image_format: str | None = None  # png, jpeg, gif, bmp, webp, tiff, heif
    encoding: str | None = None  # for text types

    @property
    def label(self) -> str:
        return _LABELS.get(self.type, "other")


_ODF = {
    b"application/vnd.oasis.opendocument.text": DocType.ODT,
    b"application/vnd.oasis.opendocument.spreadsheet": DocType.ODS,
    b"application/vnd.oasis.opendocument.presentation": DocType.ODP,
    b"application/vnd.oasis.opendocument.graphics": DocType.ODG,
    b"application/epub+zip": DocType.EPUB,
}
_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1", b"heif", b"avif"}
_EMAIL_HEADER = re.compile(
    rb"^(From|To|Subject|Date|Received|Return-Path|MIME-Version|Message-ID|Delivered-To|Content-Type):",
    re.IGNORECASE | re.MULTILINE,
)
_HTML = re.compile(rb"^\s*(<!doctype\s+html|<html[\s>])", re.IGNORECASE)
_HTML_LOOSE = re.compile(rb"<(html|head|body)[\s>]", re.IGNORECASE)


def _image(head: bytes) -> str | None:
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head.startswith(b"BM") and len(head) > 14 and head[6:10] == b"\x00\x00\x00\x00":
        return "bmp"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "tiff"
    if head[4:8] == b"ftyp" and head[8:12] in _HEIF_BRANDS:
        return "heif"
    return None


def _zip(data: bytes) -> DocType:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "mimetype" in names and zf.getinfo("mimetype").file_size <= 256:
                kind = _ODF.get(zf.read("mimetype").strip())
                if kind is not None:
                    return kind
            if "[Content_Types].xml" in names:
                if "word/document.xml" in names:
                    return DocType.DOCX
                if "ppt/presentation.xml" in names:
                    return DocType.PPTX
                if "xl/workbook.xml" in names:
                    return DocType.XLSX
    except (zipfile.BadZipFile, KeyError, OSError):
        return DocType.UNKNOWN
    return DocType.ZIP


def _ole(data: bytes) -> DocType:
    try:
        with olefile.OleFileIO(io.BytesIO(data)) as ole:
            streams = {"/".join(p).lower() for p in ole.listdir()}
    except Exception:  # olefile raises several unrelated types on damaged files
        return DocType.UNKNOWN
    if "worddocument" in streams:
        return DocType.DOC
    if "workbook" in streams or "book" in streams:
        return DocType.XLS
    if "powerpoint document" in streams:
        return DocType.PPT
    if any(s.startswith("__properties_version1.0") or s.startswith("__substg1.0_") for s in streams):
        return DocType.MSG
    return DocType.UNKNOWN


def _text(data: bytes, hint_ext: str) -> Detected:
    sample = data[:65536]
    if b"\x00" in sample and not sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return Detected(DocType.UNKNOWN)
    best = from_bytes(sample).best()
    if best is None:
        return Detected(DocType.UNKNOWN)
    encoding = best.encoding
    text = str(best)
    if sum(1 for ch in text if ord(ch) < 32 and ch not in "\t\n\r\f") > len(text) * 0.02:
        return Detected(DocType.UNKNOWN)

    stripped = sample.lstrip(b"\xef\xbb\xbf \t\r\n")
    if _HTML.match(stripped) or (hint_ext in ("html", "htm", "xhtml") and _HTML_LOOSE.search(sample)):
        return Detected(DocType.HTML, encoding=encoding)
    if stripped.startswith(b"<?xml"):
        return Detected(DocType.XML, encoding=encoding)
    if stripped[:1] in (b"{", b"["):
        try:
            json.loads(data)
            return Detected(DocType.JSON, encoding=encoding)
        except ValueError:
            pass
    header_block = sample.split(b"\n\n", 1)[0].replace(b"\r", b"")
    if len(_EMAIL_HEADER.findall(header_block)) >= 3 and _EMAIL_HEADER.match(stripped):
        return Detected(DocType.EML, encoding=encoding)
    if hint_ext in ("csv", "tsv"):
        return Detected(DocType.CSV, encoding=encoding)
    if hint_ext in ("md", "markdown"):
        return Detected(DocType.MARKDOWN, encoding=encoding)
    if hint_ext == "xml" and stripped.startswith(b"<"):
        return Detected(DocType.XML, encoding=encoding)
    return Detected(DocType.TEXT, encoding=encoding)


_MIME_HINTS = {
    "text/csv": "csv",
    "text/markdown": "md",
    "text/html": "html",
    "text/xml": "xml",
    "application/xml": "xml",
}


def hint_extension(filename: str | None, declared_mime: str | None) -> str:
    if filename and "." in filename:
        return filename.rsplit(".", 1)[1].lower()
    return _MIME_HINTS.get((declared_mime or "").split(";")[0].strip().lower(), "")


def detect(data: bytes, filename: str | None = None, declared_mime: str | None = None) -> Detected:
    if not data:
        return Detected(DocType.EMPTY)
    head = data[:32]
    if b"%PDF-" in data[:1024]:
        return Detected(DocType.PDF)
    fmt = _image(head)
    if fmt is not None:
        return Detected(DocType.IMAGE, image_format=fmt)
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return Detected(_zip(data))
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return Detected(_ole(data))
    if head.startswith(b"{\\rtf"):
        return Detected(DocType.RTF)
    return _text(data, hint_extension(filename, declared_mime))
