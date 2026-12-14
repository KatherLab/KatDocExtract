from __future__ import annotations

import io
import zipfile

import pytest

from katdocextract.detect import DocType, detect


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return buf.getvalue()


CASES = [
    (b"%PDF-1.7\n...", DocType.PDF),
    (b"\n\n%PDF-1.4", DocType.PDF),
    (b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, DocType.IMAGE),
    (b"\xff\xd8\xff\xe0" + b"\x00" * 20, DocType.IMAGE),
    (b"GIF89a" + b"\x00" * 20, DocType.IMAGE),
    (b"RIFF\x00\x00\x00\x00WEBPVP8 ", DocType.IMAGE),
    (b"II*\x00" + b"\x00" * 20, DocType.IMAGE),
    (b"MM\x00*" + b"\x00" * 20, DocType.IMAGE),
    (b"\x00\x00\x00\x18ftypheic" + b"\x00" * 20, DocType.IMAGE),
    (_zip({"[Content_Types].xml": b"", "word/document.xml": b""}), DocType.DOCX),
    (_zip({"[Content_Types].xml": b"", "ppt/presentation.xml": b""}), DocType.PPTX),
    (_zip({"[Content_Types].xml": b"", "xl/workbook.xml": b""}), DocType.XLSX),
    (_zip({"mimetype": b"application/vnd.oasis.opendocument.text"}), DocType.ODT),
    (_zip({"mimetype": b"application/vnd.oasis.opendocument.graphics"}), DocType.ODG),
    (_zip({"mimetype": b"application/epub+zip"}), DocType.EPUB),
    (_zip({"a.txt": b"hi"}), DocType.ZIP),
    (b"PK\x03\x04garbage", DocType.UNKNOWN),
    (b"{\\rtf1\\ansi Hallo}", DocType.RTF),
    (b"<!DOCTYPE html><html><body>x</body></html>", DocType.HTML),
    (b"  <html lang='de'><body>x</body></html>", DocType.HTML),
    (b'<?xml version="1.0"?><a/>', DocType.XML),
    (b'{"a": 1}', DocType.JSON),
    (b"{nicht json", DocType.TEXT),
    (b"From: a@example.org\nTo: b@example.org\nSubject: x\nDate: Mon, 1 Jan 2026\n\nText", DocType.EML),
    ("Größe 1,82 m".encode(), DocType.TEXT),
    (b"", DocType.EMPTY),
    (bytes(range(256)) * 4, DocType.UNKNOWN),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600, DocType.UNKNOWN),
]


@pytest.mark.parametrize(("data", "expected"), CASES)
def test_detect(data: bytes, expected: DocType) -> None:
    assert detect(data).type is expected


def test_declared_type_is_never_trusted() -> None:
    assert detect(b"%PDF-1.7", "scan.jpg", "image/jpeg").type is DocType.PDF
    assert detect(b"plain text", "report.pdf", "application/pdf").type is DocType.TEXT
    assert detect(bytes(range(256)) * 4, "notes.txt", "text/plain").type is DocType.UNKNOWN


def test_hints_only_pick_text_flavour() -> None:
    assert detect(b"a;b\n1;2\n", "werte.csv").type is DocType.CSV
    assert detect(b"a;b\n1;2\n", None, "text/csv").type is DocType.CSV
    assert detect(b"# Titel\n", "notiz.md").type is DocType.MARKDOWN
    assert detect(b"a;b\n1;2\n").type is DocType.TEXT


def test_labels_are_from_fixed_set() -> None:
    allowed = {"pdf", "docx", "pptx", "xlsx", "legacy_office", "odf", "image", "email", "html", "text", "other"}
    assert {detect(data).label for data, _ in CASES} <= allowed
