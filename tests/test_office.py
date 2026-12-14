from __future__ import annotations

import base64
import io
import shutil
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from katdocextract.app import create_app
from katdocextract.detect import DocType, detect
from tests import fixtures_gen as gen
from tests.conftest import AUTH, make_settings


def ocr(client: TestClient, data: bytes, mime: str = "application/octet-stream"):
    url = f"data:{mime};base64," + base64.b64encode(data).decode()
    return client.post("/v1/ocr", headers=AUTH, json={"document": {"type": "document_url", "document_url": url}})


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with TestClient(create_app(make_settings())) as c:
        yield c


def test_docx_structure_and_fidelity(client: TestClient) -> None:
    data = gen.docx()
    assert detect(data).type is DocType.DOCX
    body = ocr(client, data, "image/jpeg").json()  # declared type is wrong on purpose
    assert len(body["pages"]) == 1
    md = body["pages"][0]["markdown"]
    assert body["pages"][0]["x_extraction"]["method"] == "docling"

    # Letterhead first, footer last.
    assert md.startswith("KOPFZEILE Universitätsklinikum Musterstadt")
    assert md.rstrip().endswith("FUSSZEILE Tel. 0123 456-789")
    # Verbatim text: no markdown/HTML escaping of what the author wrote.
    assert gen.BODY in md
    assert "## Diagnosen" in md and "- Hyperkaliämie (5,4 mmol/l)" in md
    for row in gen.LAB:
        for value in row:
            assert value in md
    assert "| Kalium" in md
    # Merged cells become an HTML table instead of repeated text.
    assert '<th colspan="3">VERBUNDEN Medikation</th>' in md or '<td colspan="3">VERBUNDEN Medikation</td>' in md
    assert md.count("VERBUNDEN") == 1
    # Tracked changes: accepted state.
    assert "EINGEFUEGT" in md and "GELOESCHT" not in md


def test_docx_embedded_images_are_placed_and_flagged(client: TestClient) -> None:
    page = ocr(client, gen.docx()).json()["pages"][0]
    md = page["markdown"]
    marker = "[Bild: Text nicht transkribiert]"
    assert md.count(marker) == 1  # the logo-sized image is skipped
    assert md.index("VOR_LOGO") < md.index("VOR_BILD") < md.index(marker) < md.index("NACH_BILD")
    assert "KATDOC_IMG" not in md and "<!-- image -->" not in md
    assert page["x_extraction"]["warnings"] == ["embedded_image_not_transcribed"]


def test_pptx_one_page_per_slide(client: TestClient) -> None:
    body = ocr(client, gen.pptx()).json()
    pages = body["pages"]
    assert [p["index"] for p in pages] == [0, 1, 2]
    assert "FOLIE1 Tumorboard" in pages[0]["markdown"] and "NOTIZ1 intern" in pages[0]["markdown"]
    assert "FOLIE2" not in pages[0]["markdown"]
    assert "| Kalium" in pages[1]["markdown"] and "36,5 ± 0,5" in pages[1]["markdown"]
    assert pages[2]["markdown"] == ""
    assert body["usage_info"]["pages_processed"] == 3


def test_pptx_notes_can_be_disabled() -> None:
    with TestClient(create_app(make_settings(include_speaker_notes=False))) as c:
        assert "NOTIZ1" not in ocr(c, gen.pptx()).json()["pages"][0]["markdown"]


def test_xlsx_sections_per_sheet(client: TestClient) -> None:
    body = ocr(client, gen.xlsx()).json()
    assert len(body["pages"]) == 1
    md = body["pages"][0]["markdown"]
    assert md.index("## Blatt: Labor") < md.index("| Kalium") < md.index("## Blatt: Medikation & Plan")
    assert "VERBUNDEN Medikation" in md and "| Ramipril" in md
    assert body["pages"][0]["x_extraction"]["warnings"] == []


def test_xlsx_large_sheet_is_truncated_with_notice() -> None:
    with TestClient(create_app(make_settings(max_sheet_cells=400))) as c:
        page = ocr(c, gen.xlsx(big_rows=500)).json()["pages"][0]
    md = page["markdown"]
    assert "sheet_truncated" in page["x_extraction"]["warnings"]
    assert "> **Hinweis:** Blatt gekürzt. 100 von 500 Zeilen ausgegeben (Limit 400 Zellen)." in md
    assert "| Z98" in md and "Z100" not in md
    assert "| Kalium" in md  # other sheets are untouched


def test_xlsx_formula_without_cached_value_warns(client: TestClient) -> None:
    page = ocr(client, gen.xlsx(uncached_formula=True)).json()["pages"][0]
    assert "=F1*2" not in page["markdown"]
    assert "formula_without_cached_value" in page["x_extraction"]["warnings"]


def test_odt_is_read_natively(client: TestClient) -> None:
    data = gen.odt()
    assert detect(data).type is DocType.ODT
    md = ocr(client, data).json()["pages"][0]["markdown"]
    assert "ODT Titel" in md and "ODT Text Kalium 5,4 mmol/l" in md


def test_damaged_office_file_is_422(client: TestClient) -> None:
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<broken")
        zf.writestr("word/document.xml", "GEHEIM <not xml")
    r = ocr(client, buf.getvalue())
    assert r.status_code == 422
    assert "GEHEIM" not in r.text


def test_ready_reports_components(client: TestClient) -> None:
    body = client.get("/ready").json()
    assert body["components"]["docling"] is True


def test_real_process_pool_and_backpressure() -> None:
    with TestClient(create_app(make_settings(docling_workers=1))) as c:
        pool = c.app.state.services.pool  # type: ignore[attr-defined]
        assert pool.ready and pool._executor is not None
        assert "| Kalium" in ocr(c, gen.docx()).json()["pages"][0]["markdown"]
        pool.max_queue = 0
        assert ocr(c, gen.docx()).status_code == 429


needs_libreoffice = pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")


def _soffice_convert(data: bytes, source_ext: str, target: str, tmp_path) -> bytes:  # type: ignore[no-untyped-def]
    """Produce a legacy fixture from a modern one, the way a user's Office would have saved it."""
    import subprocess

    src = tmp_path / f"fixture.{source_ext}"
    src.write_bytes(data)
    profile = (tmp_path / "profile").as_uri()
    subprocess.run(
        [
            "soffice",
            f"-env:UserInstallation={profile}",
            "--headless",
            "--convert-to",
            target,
            "--outdir",
            tmp_path,
            src,
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    return (tmp_path / f"fixture.{target.split(':')[0]}").read_bytes()


@needs_libreoffice
def test_legacy_rtf_via_libreoffice(client: TestClient) -> None:
    rtf = rb"{\rtf1\ansi\deff0 {\fonttbl{\f0 Arial;}}\f0 RTF Befund: Kalium 5,4 mmol/l\par Gr\'f6\'dfe 1,82 m\par}"
    assert detect(rtf).type is DocType.RTF
    md = ocr(client, rtf).json()["pages"][0]["markdown"]
    assert "RTF Befund: Kalium 5,4 mmol/l" in md and "Größe 1,82 m" in md


@needs_libreoffice
def test_legacy_doc(client: TestClient, tmp_path) -> None:  # type: ignore[no-untyped-def]
    doc = _soffice_convert(gen.docx(), "docx", "doc", tmp_path)
    assert detect(doc).type is DocType.DOC
    page = ocr(client, doc, "application/msword").json()["pages"][0]
    md = page["markdown"]
    assert gen.BODY in md and "KOPFZEILE" in md and "FUSSZEILE" in md
    for row in gen.LAB:
        for value in row:
            assert value in md
    assert "[Bild: Text nicht transkribiert]" in md


@needs_libreoffice
def test_legacy_xls(client: TestClient, tmp_path) -> None:  # type: ignore[no-untyped-def]
    xls = _soffice_convert(gen.xlsx(), "xlsx", "xls", tmp_path)
    assert detect(xls).type is DocType.XLS
    md = ocr(client, xls).json()["pages"][0]["markdown"]
    assert "## Blatt: Labor" in md and "## Blatt: Medikation & Plan" in md
    assert "| Kalium" in md and "36,5 ± 0,5" in md


@needs_libreoffice
def test_legacy_ppt_and_odf(client: TestClient, tmp_path) -> None:  # type: ignore[no-untyped-def]
    ppt = _soffice_convert(gen.pptx(), "pptx", "ppt", tmp_path)
    assert detect(ppt).type is DocType.PPT
    pages = ocr(client, ppt).json()["pages"]
    assert len(pages) == 3 and "FOLIE1 Tumorboard" in pages[0]["markdown"] and "| Kalium" in pages[1]["markdown"]

    ods = _soffice_convert(gen.xlsx(), "xlsx", "ods", tmp_path)
    assert detect(ods).type is DocType.ODS
    assert "| Kalium" in ocr(client, ods).json()["pages"][0]["markdown"]

    odp = _soffice_convert(gen.pptx(), "pptx", "odp", tmp_path)
    assert detect(odp).type is DocType.ODP
    pages = ocr(client, odp).json()["pages"]
    assert len(pages) == 3
    assert "FOLIE1 Tumorboard" in pages[0]["markdown"] and "NOTIZ1 intern" in pages[0]["markdown"]
    assert "| Kalium" in pages[1]["markdown"] and "FOLIE1" not in pages[1]["markdown"]


@needs_libreoffice
def test_libreoffice_timeout_kills_and_reports_504() -> None:
    with TestClient(create_app(make_settings(libreoffice_timeout_s=0.01))) as c:
        lo = c.app.state.services.libreoffice  # type: ignore[attr-defined]
        assert ocr(c, rb"{\rtf1\ansi x}").status_code == 504
        assert lo.timeouts >= 1 and lo.busy == 0


@needs_libreoffice
def test_libreoffice_leaves_no_temp_files(client: TestClient) -> None:
    import glob
    import tempfile

    ocr(client, rb"{\rtf1\ansi GEHEIM}")
    assert glob.glob(f"{tempfile.gettempdir()}/katdoc_lo_*") == []


def test_legacy_without_libreoffice_is_415() -> None:
    with TestClient(create_app(make_settings(libreoffice_cmd=""))) as c:
        c.app.state.services.libreoffice.cmd = None  # type: ignore[attr-defined]
        assert ocr(c, rb"{\rtf1\ansi x}").status_code == 415
