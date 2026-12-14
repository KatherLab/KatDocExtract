"""HTML, EPUB, CSV, e-mail with attachments, ZIP archives and the error cases around them."""

from __future__ import annotations

import base64
import io
import zipfile
from typing import Any

import pytest
from fastapi.testclient import TestClient

from katdocextract.app import create_app
from katdocextract.detect import DocType, detect
from katdocextract.pipeline import container
from tests import fixtures_gen as gen
from tests.conftest import AUTH, make_settings, needs_models
from tests.mock_vlm import MockVlm

VLM = {"vlm_base_url": "http://vlm.internal/v1", "vlm_model": "test-model", "vlm_retry_backoff_s": 0.0}


def app(mock: MockVlm | None = None, **overrides: Any) -> TestClient:
    if mock is None:
        return TestClient(create_app(make_settings(**overrides)))
    return TestClient(create_app(make_settings(**{**VLM, **overrides}), vlm_transport=mock))


def ocr(client: TestClient, data: bytes, name: str | None = None) -> Any:
    url = "data:application/octet-stream;base64," + base64.b64encode(data).decode()
    document = {"type": "document_url", "document_url": url, "document_name": name}
    return client.post("/v1/ocr", headers=AUTH, json={"document": document})


def page(client: TestClient, data: bytes, name: str | None = None) -> dict[str, Any]:
    r = ocr(client, data, name)
    assert r.status_code == 200, r.text
    pages = r.json()["pages"]
    assert len(pages) == 1 and pages[0]["index"] == 0
    return pages[0]  # type: ignore[no-any-return]


def test_html() -> None:
    assert detect(gen.html()).type is DocType.HTML
    with app() as c:
        p = page(c, gen.html())
    md = p["markdown"]
    assert p["x_extraction"] == {**p["x_extraction"], "method": "docling", "warnings": []}
    assert "GEHEIM" not in md and "color: red" not in md  # scripts and styles are gone
    assert md.count("Befundbericht") == 1  # the <title> is not repeated as a heading
    assert "Größe 1,82 m, Gewicht 84,5 kg, RR 135/85 mmHg, Übelkeit ≥ 3 Tage, pH < 7,35 & pCO2 > 45." in md
    assert "- Hyperkaliämie (5,4 mmol/l)" in md and "| CRP" in md and "< 0,5" in md
    assert '<td colspan="2">VERBUNDEN Medikation</td>' in md
    assert md.index("KOPF Universitätsklinikum") < md.index("# Befundbericht") < md.index("FUSS Tel.")
    assert "tracker.invalid" not in md  # remote images are neither fetched nor linked


def test_html_in_other_encoding_and_fragment() -> None:
    with app() as c:
        legacy = '<html><head><meta charset="iso-8859-1"></head><body><p>Größe 1,82 m – Übelkeit</p></body></html>'
        assert "Größe 1,82 m" in page(c, legacy.encode("iso-8859-1", errors="replace"))["markdown"]
        fragment = b"<html><body><p>Nur ein Absatz mit Kalium 5,4 mmol/l</p></body></html>"
        assert page(c, fragment)["markdown"] == "Nur ein Absatz mit Kalium 5,4 mmol/l"


def test_epub_chapters_in_order() -> None:
    assert detect(gen.epub()).type is DocType.EPUB
    with app() as c:
        md = page(c, gen.epub())["markdown"]
    assert md.index("# Kapitel 1") < md.index("EPUB1 Text mit Kalium 5,4 mmol/l") < md.index("# Kapitel 2")
    assert md.index("# Kapitel 2") < md.index("EPUB2 Text")


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
def test_csv_as_table(delimiter: str) -> None:
    rows = [
        ["Parameter", "Wert", "Einheit"],
        ["Kalium", "5.4", "mmol/l"],
        ["CRP", "< 0.5", "mg/dl"],
        ["Datum", "01.02.1960", ""],
    ]
    data = "\n".join(delimiter.join(row) for row in rows).encode()
    with app() as c:
        p = page(c, data, "werte.csv")
    assert p["markdown"].splitlines() == [
        "| Parameter | Wert | Einheit |",
        "| --- | --- | --- |",
        "| Kalium | 5.4 | mmol/l |",
        "| CRP | < 0.5 | mg/dl |",
        "| Datum | 01.02.1960 |  |",
    ]
    assert p["x_extraction"]["method"] == "passthrough"


def test_csv_quoting_encoding_and_limit() -> None:
    data = 'Text;Wert\n"mit ; und |";"Zeile1\nZeile2"\nGröße;"1,82"\n'.encode("cp1252")
    with app(max_sheet_cells=40) as c:
        md = page(c, data, "t.csv")["markdown"]
        assert "| mit ; und \\| | Zeile1<br>Zeile2 |" in md and "| Größe | 1,82 |" in md

        big = "a,b,c,d\n" + "\n".join(f"{i},x,y,z" for i in range(100))
        p = page(c, big.encode(), "big.csv")
    assert p["x_extraction"]["warnings"] == ["table_truncated"]
    assert "| 8,x,y,z" not in p["markdown"] and "| 8 | x | y | z |" in p["markdown"] and "| 9 | x" not in p["markdown"]
    assert "> **Hinweis:** Tabelle gekürzt. 10 von 101 Zeilen ausgegeben (Limit 40 Zellen)." in p["markdown"]


def test_email_headers_body_and_attachments() -> None:
    mail = gen.eml(
        [
            ("brief.docx", gen.docx(), "application/pdf"),  # the sender's MIME type is wrong on purpose
            ("werte.csv", b"a,b\n1,2\n", "text/csv"),
            ("daten.bin", b"\x00\x01\x02\x03" * 50, "application/octet-stream"),
            ("leer.txt", b"", "text/plain"),
        ]
    )
    assert detect(mail).type is DocType.EML
    with app() as c:
        p = page(c, mail)
    md = p["markdown"]
    assert md.startswith(
        '**Von:** "Dr. Erika Musterärztin" <erika@klinik.example>\n'
        "**An:** Hausarzt Müller <mueller@praxis.example>\n"
        "**Cc:** station3@klinik.example\n"
        "**Datum:** Mon, 06 Apr 2026 09:15:00 +0200\n"
        "**Betreff:** Entlassbrief Max Mustermann – Kalium 5,4 mmol/l\n\n"
        "MAILTEXT Sehr geehrter Herr Kollege,\n\nanbei der Brief. Größe 1,82 m, pH < 7,35.\n\nMfG\n\n"
        "## Anhang: brief.docx\n\n"
    )
    assert "HTMLTEXT" not in md  # the plain-text alternative is the body; the HTML twin is not repeated
    order = [md.index(s) for s in ("## Anhang: brief.docx", "## Arztbrief", "## Anhang: werte.csv", "| a | b |")]
    assert order == sorted(order)
    assert md.index("## Anhang: daten.bin\n\n[Anhang nicht unterstützt]") < md.index("## Anhang: leer.txt")
    assert md.endswith("## Anhang: leer.txt")
    assert p["x_extraction"]["method"] == "docling"
    assert p["x_extraction"]["warnings"] == ["embedded_image_not_transcribed", "attachment_unsupported"]


def test_email_html_body_is_used_when_plain_text_is_a_stub() -> None:
    with app() as c:
        md = page(c, gen.eml(html_only=True))["markdown"]
    assert "HTML-fähigen Client" not in md
    assert "HTMLTEXT Sehr geehrter Herr Kollege," in md and "**Kalium 5,4 mmol/l**" in md


def test_email_nesting_depth() -> None:
    level3 = gen.eml([("zu_tief.txt", b"ZU TIEF", "text/plain")])
    level2 = gen.eml([("tief.txt", b"TIEF Text", "text/plain")], inner=level3)
    mail = gen.eml(inner=level2)
    with app() as c:
        p = page(c, mail)
        md = p["markdown"]
        assert md.count("**Betreff:**") == 3  # all three messages are shown
        assert "TIEF Text" in md and "ZU TIEF" not in md
        assert "## Anhang: zu_tief.txt\n\n[Anhang nicht verarbeitet: Verschachtelung zu tief]" in md
        assert p["x_extraction"]["warnings"] == ["attachment_depth_exceeded"]
    with app(attachment_max_depth=0) as c:
        p = page(c, gen.eml([("a.txt", b"INHALT", "text/plain")]))
    assert "INHALT" not in p["markdown"] and "MAILTEXT" in p["markdown"]


def test_email_images_and_attachment_limit() -> None:
    logo, scan = gen.png(120, 60), gen.png(900, 600)
    import email
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"], msg["Date"] = (
        "a@x.example",
        "b@x.example",
        "Bilder",
        "Mon, 06 Apr 2026 09:15:00 +0200",
    )
    msg.set_content("Text der Nachricht")
    msg.add_attachment(logo, maintype="image", subtype="png", disposition="inline", cid="<logo>")
    msg.add_attachment(scan, maintype="image", subtype="png", filename="befund.png")
    assert email.message_from_bytes(msg.as_bytes())  # well-formed
    mock = MockVlm("SCAN Befund per VLM")
    with app(mock) as c:
        p = page(c, msg.as_bytes())
    assert len(mock.payloads) == 1  # the inline signature logo is not sent to the model
    assert p["markdown"].endswith("## Anhang: befund.png\n\nSCAN Befund per VLM")
    assert "Anhang 1" not in p["markdown"] and p["x_extraction"]["method"] == "mixed"

    many = gen.eml([(f"n{i}.txt", f"TEXT{i}".encode(), "text/plain") for i in range(5)])
    with app(max_attachments=3) as c:
        p = page(c, many)
    assert "TEXT2" in p["markdown"] and "TEXT3" not in p["markdown"]
    assert "> **Hinweis:** 2 weitere Anhänge wurden nicht verarbeitet (Limit 3)." in p["markdown"]
    assert p["x_extraction"]["warnings"] == ["attachments_omitted"]


@needs_models
def test_email_with_pdf_attachment_and_failing_attachment() -> None:
    mail = gen.eml(
        [
            ("brief.pdf", gen.pdf_digital(2), "application/pdf"),
            ("kaputt.pdf", b"%PDF-1.7\nGEHEIM kaputt", "application/pdf"),
            ("geschuetzt.pdf", gen.pdf_protected("geheim"), "application/pdf"),
        ]
    )
    with app() as c:
        p = page(c, mail)
    md = p["markdown"]
    assert md.index("## Anhang: brief.pdf") < md.index("## Abschnitt 1 Anamnese") < md.index("## Abschnitt 2 Anamnese")
    assert "## Anhang: kaputt.pdf\n\n[Anhang konnte nicht verarbeitet werden]" in md and "GEHEIM" not in md
    assert p["x_extraction"]["warnings"] == ["attachment_failed:invalid_document", "attachment_failed:encrypted"]


def test_outlook_msg_is_mapped_like_eml(monkeypatch: pytest.MonkeyPatch) -> None:
    import datetime as dt
    from types import SimpleNamespace as NS

    import oxmsg

    fake = NS(
        sender="Dr. Erika Musterärztin <erika@klinik.example>",
        recipients=[
            NS(name="Hausarzt Müller", email_address="mueller@praxis.example"),
            NS(name="", email_address="x@y.example"),
        ],
        sent_date=dt.datetime(2026, 4, 6, 9, 15, tzinfo=dt.UTC),
        subject="Entlassbrief\r\nmit Umbruch",
        body="MSGTEXT Kalium 5,4 mmol/l",
        html_body=None,
        attachments=[
            NS(file_name="werte.csv", file_bytes=b"a,b\n1,2\n", mime_type="text/csv", attached_by_value=True),
            NS(file_name="eingebettet.msg", file_bytes=None, mime_type=None, attached_by_value=False),
        ],
    )
    monkeypatch.setattr(oxmsg.Message, "load", classmethod(lambda _cls, _data: fake))
    mail = container.parse_msg(b"irrelevant")
    assert mail.headers == [
        ("Von", "Dr. Erika Musterärztin <erika@klinik.example>"),
        ("An", "Hausarzt Müller <mueller@praxis.example>, x@y.example"),
        ("Datum", "2026-04-06 09:15:00+00:00"),
        ("Betreff", "Entlassbrief mit Umbruch"),
    ]
    assert mail.text == "MSGTEXT Kalium 5,4 mmol/l"
    assert [(p.name, p.problem) for p in mail.parts] == [("werte.csv", ""), ("eingebettet.msg", "unsupported")]


def test_damaged_outlook_msg_is_422() -> None:
    import olefile

    assert olefile  # an OLE header without a valid directory
    data = bytes.fromhex("d0cf11e0a1b11ae1") + b"\x00" * 600
    with app() as c:
        r = ocr(c, data, "mail.msg")
    assert r.status_code in (415, 422) and "pages" not in r.json()


def test_zip_is_rejected_by_default_and_processed_when_enabled() -> None:
    archive = gen.zip_archive(
        {
            "a/brief.txt": b"ZIPTEXT Kalium 5,4",
            "b.csv": b"x,y\n1,2\n",
            "__MACOSX/._brief.txt": b"junk",
            "innen.zip": gen.zip_archive({"tief.txt": b"INNEN Text"}),
            "c.bin": b"\x00\x01\x02" * 40,
        }
    )
    assert detect(archive).type is DocType.ZIP
    with app() as c:
        r = ocr(c, archive)
        assert r.status_code == 415 and r.json()["error"]["code"] == "unsupported_type"
    with app(allow_zip=True) as c:
        p = page(c, archive)
    md = p["markdown"]
    assert md.startswith("## Datei: a/brief.txt\n\nZIPTEXT Kalium 5,4\n\n## Datei: b.csv\n\n| x | y |")
    assert "__MACOSX" not in md
    assert "## Datei: innen.zip\n\n## Datei: tief.txt\n\nINNEN Text" in md
    assert md.endswith("## Datei: c.bin\n\n[Anhang nicht unterstützt]")
    assert p["x_extraction"] == {**p["x_extraction"], "method": "passthrough", "warnings": ["attachment_unsupported"]}


def test_zip_bombs_are_refused() -> None:
    bomb = gen.zip_archive({"null.txt": b"0" * 5_000_000})  # 5 MB from a few KB
    many = gen.zip_archive({f"{i}.txt": b"x" for i in range(30)})
    with app(allow_zip=True, zip_max_entries=20) as c:
        assert ocr(c, bomb).status_code == 413
        assert ocr(c, many).status_code == 413
    with app(allow_zip=True, zip_max_total_mb=1, zip_max_ratio=100000) as c:
        assert ocr(c, bomb).status_code == 413
    # A lying size field in the directory does not get past the limit either.
    honest = gen.zip_archive({"a.txt": b"A" * 300_000})
    info = zipfile.ZipFile(io.BytesIO(honest)).infolist()[0]
    assert info.file_size == 300_000
    assert container.read_zip(honest, 10, 1_000_000, 100000)[0].data == b"A" * 300_000
    with pytest.raises(Exception, match="too large"):
        container.read_zip(honest, 10, 200_000, 100000)


def test_unknown_binary_and_damaged_documents() -> None:
    with app() as c:
        r = ocr(c, b"\x7fELF\x02\x01\x01" + b"\x00" * 200)
        assert r.status_code == 415 and r.json()["error"]["code"] == "unsupported_type"
        broken_docx = gen.docx()[:2000]
        assert ocr(c, broken_docx).status_code in (415, 422)
        r = ocr(c, gen.zip_archive({"word/document.xml": b"<GEHEIM", "[Content_Types].xml": b"<x"}))
        assert r.status_code in (415, 422) and "GEHEIM" not in r.text
