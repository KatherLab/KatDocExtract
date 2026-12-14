from __future__ import annotations

import base64
import io
import shutil
from typing import Any

import pytest
from fastapi.testclient import TestClient

from katdocextract.app import create_app
from katdocextract.pipeline import pdf as pdf_flow
from katdocextract.pipeline.pdf_worker import DoclingPage, PdfOptions, inspect_pdf, is_garbled
from tests import fixtures_gen as gen
from tests.conftest import AUTH, make_settings, needs_models
from tests.mock_vlm import MockVlm

VLM = {"vlm_base_url": "http://vlm.internal/v1", "vlm_model": "test-model", "vlm_retry_backoff_s": 0.0}


def app(mock: MockVlm | None, **overrides: Any) -> TestClient:
    if mock is None:
        return TestClient(create_app(make_settings(**overrides)))
    return TestClient(create_app(make_settings(**{**VLM, **overrides}), vlm_transport=mock))


def ocr(client: TestClient, data: bytes, **extra: Any) -> Any:
    url = "data:application/pdf;base64," + base64.b64encode(data).decode()
    return client.post(
        "/v1/ocr", headers=AUTH, json={"document": {"type": "document_url", "document_url": url}, **extra}
    )


def kinds(data: bytes) -> list[str]:
    return [p.kind for p in inspect_pdf(data, PdfOptions(), 300)]


def test_page_classification() -> None:
    assert kinds(gen.pdf_mixed()) == ["digital", "scanned", "mixed", "scanned_with_ocr_layer"]
    assert kinds(gen.pdf_digital(2)) == ["digital", "digital"]
    assert kinds(gen.pdf_scan(2)) == ["scanned", "scanned"]
    assert kinds(gen.pdf_form()) == ["form"]
    assert kinds(gen.pdf_rotated()) == ["digital"]
    assert kinds(gen.pdf_figure()) == ["digital"]
    assert kinds(gen.pdf_garbled()) == ["garbled"]
    assert kinds(gen.pdf_with_blank_page()) == ["digital", "empty", "digital"]
    assert kinds(gen.pdf_letterhead(1)) == ["mixed"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Sehr geehrte Frau Kollegin, wir berichten über Herrn Max Mustermann, geb. 01.02.1960.", False),
        ("Hb 13,4 g/dl; K 5,4 mmol/l; CRP < 0,5 mg/dl; Krea 88 µmol/l; RR 135/85 mmHg; T 38,2 °C", False),
        ("Name: ........................ Geburtsdatum: ____________ Station: ............ ☐ ja ☒ nein", False),
        ("Пациент поступил в стационар с жалобами на боль в груди и одышку при нагрузке.", False),
        ("Kurz", False),
        ("Befund ���� unauff�llig �� Diagnose ���", True),
        ("", True),
        ("Xkcw qzrt bnmpf trwq hjkl wrtz pfgh xcvb nmqw " * 5, True),
        ("#$%&'\"!?+<>{}~^`@ " * 10, True),
    ],
)
def test_garbled_detection(text: str, expected: bool) -> None:
    assert is_garbled(text) is expected


@needs_models
def test_digital_pdf_needs_no_vision_model() -> None:
    mock = MockVlm()
    with app(mock) as c:
        body = ocr(c, gen.pdf_digital(2)).json()
    assert mock.payloads == [] and mock.orientation_calls == 0
    assert [p["index"] for p in body["pages"]] == [0, 1]
    for n, page in enumerate(body["pages"], start=1):
        md = page["markdown"]
        assert page["x_extraction"]["method"] == "docling" and page["x_extraction"]["warnings"] == []
        assert page["dimensions"] == {"dpi": 200, "width": 1654, "height": 2339}
        # Running header first, footer last, body in between and only this page's content.
        assert md.startswith("KOPFZEILE Universitätsklinikum Musterstadt")
        assert md.endswith(f"FUSSZEILE Seite {n}")
        assert f"## Abschnitt {n} Anamnese" in md and f"Abschnitt {3 - n} Anamnese" not in md
        assert md.count(f"ABSATZ{n}.") == 3
        for value in ("1,82 m", "84,5 kg", "135/85 mmHg", "≥ 3 Tage", "pH < 7,35 & pCO2 > 45", "Max_Mustermann"):
            assert value in md, value
        for row in gen.LAB:
            assert "| " + " | ".join(cell for cell in row) in " ".join(md.split()).replace("  ", " "), row
        assert md.count("<table>") == 1 and '<td colspan="3">VERBUNDEN Medikation</td>' in md
        assert "<td>Metformin</td><td>1000 mg</td><td>1-0-1</td>" in md


@needs_models
def test_mixed_pdf_reads_pixels_only_where_needed() -> None:
    def script(_n: int, image: Any, _p: dict[str, Any]) -> str:
        return "VLM Ganzseite" if image.height > 1000 else "VLM Screenshot Natrium 139 mmol/l"

    mock = MockVlm(script)
    with app(mock) as c:
        pages = ocr(c, gen.pdf_mixed()).json()["pages"]
    assert [p["x_extraction"]["method"] for p in pages] == ["docling", "vlm", "mixed", "vlm"]
    assert len(mock.payloads) == 3 and mock.orientation_calls == 2  # only full-page scans are checked
    assert pages[0]["markdown"] == "DIGITAL1 Dies ist eine digitale Seite mit Kalium 5,4 mmol/l."
    assert pages[1]["markdown"] == "VLM Ganzseite"
    md = pages[2]["markdown"]
    assert md.index("oberhalb") < md.index("VLM Screenshot Natrium 139 mmol/l") < md.index("unterhalb")
    # The scanner's own OCR layer is not trusted by default.
    assert pages[3]["markdown"] == "VLM Ganzseite" and "Entlassbnef" not in pages[3]["markdown"]
    assert all(p["x_extraction"]["warnings"] == [] for p in pages)
    assert max(mock.images[0].size) <= 2048


@needs_models
def test_scanner_ocr_layer_can_be_trusted_by_configuration() -> None:
    mock = MockVlm()
    with app(mock, trust_scanner_ocr_layer=True) as c:
        page = ocr(c, gen.pdf_mixed(), pages=[3]).json()["pages"][0]
    assert page["index"] == 3 and "Entlassbnef" in page["markdown"]
    assert page["x_extraction"] == {**page["x_extraction"], "method": "docling", "warnings": ["scanner_ocr_layer_used"]}
    assert mock.payloads == []


@needs_models
def test_without_vision_model_text_pages_still_work() -> None:
    with app(None) as c:
        r = ocr(c, gen.pdf_mixed())
        pages = r.json()["pages"]
        assert r.status_code == 200
        assert pages[0]["x_extraction"]["warnings"] == []
        assert pages[1]["markdown"] == "[Seite konnte nicht verarbeitet werden]"
        assert pages[1]["x_extraction"]["warnings"] == ["page_failed:vlm_unavailable"]
        assert "[Bild: Text nicht transkribiert]" in pages[2]["markdown"]
        assert pages[2]["x_extraction"]["warnings"] == ["embedded_image_not_transcribed"]
        assert "Entlassbnef" in pages[3]["markdown"]
        assert pages[3]["x_extraction"]["warnings"] == ["vlm_unavailable_used_ocr_layer"]
        # Nothing but scans: the request cannot be served at all.
        r = ocr(c, gen.pdf_scan(2))
        assert r.status_code == 503 and r.json()["error"]["code"] == "vlm_unavailable"
        # Form values are burnt into the text layer as a fallback.
        page = ocr(c, gen.pdf_form()).json()["pages"][0]
        assert "FELDWERT Mustermann" in page["markdown"]
        assert page["x_extraction"]["warnings"] == ["vlm_unavailable_form_from_text_layer"]


def test_only_requested_pages_are_processed() -> None:
    mock = MockVlm()
    with app(mock) as c:
        body = ocr(c, gen.pdf_scan(5), pages=[1, 3]).json()
        assert [p["index"] for p in body["pages"]] == [1, 3]
        assert len(mock.payloads) == 2
        assert ocr(c, gen.pdf_scan(2), pages=[7]).status_code == 400


def test_scans_are_turned_upright_before_transcription() -> None:
    mock = MockVlm()
    mock.orientation = "B"  # field B shows the page rotated 90° clockwise
    with app(mock) as c:
        ocr(c, gen.pdf_scan(1, rotate=270))
    assert mock.orientation_calls == 1
    portrait = mock.images[0]
    assert portrait.width > portrait.height  # the page image was rotated by 90° before it was read

    mock = MockVlm()
    mock.orientation = "Keine Ahnung"
    with app(mock) as c:
        ocr(c, gen.pdf_scan(1))
    assert mock.images[0].height > mock.images[0].width  # unclear answer: left alone

    mock = MockVlm()
    with app(mock, orientation_detection=False) as c:
        ocr(c, gen.pdf_scan(1))
    assert mock.orientation_calls == 0 and len(mock.payloads) == 1


def test_form_and_garbled_pages_go_to_the_vision_model() -> None:
    mock = MockVlm("Name: FELDWERT Mustermann")
    with app(mock) as c:
        for data in (gen.pdf_form(), gen.pdf_garbled()):
            page = ocr(c, data).json()["pages"][0]
            assert page["x_extraction"]["method"] == "vlm" and page["markdown"] == "Name: FELDWERT Mustermann"
    assert len(mock.payloads) == 2 and mock.orientation_calls == 0
    # The rendered form shows the field value (dark pixels where the value is drawn).
    form = mock.images[0].convert("L")
    assert form.crop((form.width // 4, form.height // 9, form.width // 2, form.height // 6)).getextrema()[0] < 128


@needs_models
def test_rotated_page_figure_text_and_blank_page() -> None:
    mock = MockVlm()
    with app(mock) as c:
        page = ocr(c, gen.pdf_rotated()).json()["pages"][0]
        assert page["markdown"].count("GEDREHT Zeile") == 6 and "5,4 mmol/l" in page["markdown"]

        md = ocr(c, gen.pdf_figure()).json()["pages"][0]["markdown"]
        assert md.index("GRAFIK Seite") < md.index("ACHSE0") < md.index("GRAFIK Text unter")
        for label in ("ACHSE3", "WERT40", "WERT120", "WERT80", "WERT200"):
            assert label in md

        pages = ocr(c, gen.pdf_with_blank_page()).json()["pages"]
        assert [p["x_extraction"]["method"] for p in pages] == ["docling", "none", "docling"]
        assert pages[1]["markdown"] == "" and "DRITTE" in pages[2]["markdown"]
    assert mock.payloads == []


@needs_models
def test_repeated_image_is_transcribed_once() -> None:
    mock = MockVlm("BRIEFKOPF Klinik Musterstadt")
    with app(mock) as c:
        pages = ocr(c, gen.pdf_letterhead(3)).json()["pages"]
    assert len(mock.payloads) == 1
    for n, page in enumerate(pages, start=1):
        assert page["x_extraction"]["method"] == "mixed"
        assert page["markdown"].index("BRIEFKOPF") < page["markdown"].index(f"BRIEF Seite {n}")


@needs_models
def test_protected_damaged_and_oversized_pdfs() -> None:
    with app(None, max_pages=3) as c:
        r = ocr(c, gen.pdf_protected("geheim"))
        assert r.status_code == 422 and r.json()["error"]["code"] == "encrypted" and "EINGESCHRAENKT" not in r.text
        r = ocr(c, gen.pdf_protected(""))  # restrictions only: readable
        assert r.status_code == 200 and "EINGESCHRAENKT lesbar" in r.json()["pages"][0]["markdown"]
        assert ocr(c, b"%PDF-1.7\nGEHEIM kaputt").status_code == 422
        r = ocr(c, gen.pdf_scan(4))
        assert r.status_code == 422 and r.json()["error"]["code"] == "too_many_pages"


def test_lost_text_is_noticed_and_read_from_pixels(monkeypatch: pytest.MonkeyPatch) -> None:
    def lossy(_data: bytes, first: int, last: int, *_: Any) -> dict[int, DoclingPage]:
        return {0: DoclingPage("nur ein Bruchteil", 15)} if first == 0 else {}  # page 1 is missing entirely

    monkeypatch.setattr(pdf_flow, "convert_pages", lossy)
    mock = MockVlm("VLM hat die Seite gelesen")
    with app(mock) as c:
        pages = ocr(c, gen.pdf_with_blank_page()).json()["pages"]
    assert pages[0]["markdown"] == "VLM hat die Seite gelesen" and pages[0]["x_extraction"]["method"] == "vlm"
    assert pages[0]["x_extraction"]["warnings"] == ["text_coverage_low_used_vlm"]
    assert pages[2]["x_extraction"]["warnings"] == ["docling_failed_used_vlm"]

    with app(None) as c:  # no model to fall back to: deliver what there is, flagged
        pages = ocr(c, gen.pdf_with_blank_page()).json()["pages"]
    assert pages[0]["markdown"] == "nur ein Bruchteil" and pages[0]["x_extraction"]["warnings"] == ["text_coverage_low"]
    assert pages[2]["x_extraction"]["warnings"] == ["page_failed:docling_failed"]


@needs_models
def test_time_budget_delivers_finished_pages_and_marks_the_rest() -> None:
    mock = MockVlm()
    mock.delay = 5.0
    with app(mock, request_budget_s=2.0, orientation_detection=False) as c:
        r = ocr(c, gen.pdf_mixed())
        pages = r.json()["pages"]
        assert r.status_code == 200
        assert pages[0]["x_extraction"]["method"] == "docling" and pages[0]["x_extraction"]["warnings"] == []
        assert pages[1]["markdown"] == "[Seite konnte nicht verarbeitet werden]"
        assert pages[1]["x_extraction"]["warnings"] == ["page_failed:budget_exceeded"]
        r = ocr(c, gen.pdf_scan(2))
        assert r.status_code == 504 and r.json()["error"]["code"] == "budget_exceeded"


def test_many_scanned_pages_keep_order_and_respect_limits() -> None:
    mock = MockVlm(lambda _n, image, _p: "Seite")
    with app(mock, vlm_request_concurrency=3, orientation_detection=False) as c:
        pages = ocr(c, gen.pdf_scan(14)).json()["pages"]
    assert [p["index"] for p in pages] == list(range(14)) and len(mock.payloads) == 14
    assert mock.max_inflight == 3


def test_logs_have_page_kinds_but_no_content(log_output: io.StringIO) -> None:
    mock = MockVlm("GEHEIM Befund")
    with app(mock) as c:
        ocr(c, gen.pdf_scan(1))
    logs = log_output.getvalue()
    assert '"page_kinds": {"scanned": 1}' in logs
    assert "GEHEIM" not in logs and "SCAN Seite" not in logs


@needs_models
def test_real_process_pool_runs_text_and_pixel_pages_in_parallel() -> None:
    mock = MockVlm("VLM Seite")
    with app(mock, docling_workers=2) as c:
        pages = ocr(c, gen.pdf_digital(6)).json()["pages"]
        assert [p["x_extraction"]["method"] for p in pages] == ["docling"] * 6
        assert all(f"## Abschnitt {n} Anamnese" in p["markdown"] for n, p in enumerate(pages, start=1))
        pages = ocr(c, gen.pdf_mixed()).json()["pages"]
        assert [p["x_extraction"]["method"] for p in pages] == ["docling", "vlm", "mixed", "vlm"]
        assert c.app.state.services.pool.restarts == 0  # type: ignore[attr-defined]


@needs_models
@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_drawing_goes_through_pdf() -> None:
    from katdocextract.detect import DocType, detect

    assert detect(gen.odg()).type is DocType.ODG
    with app(None) as c:
        page = ocr(c, gen.odg()).json()["pages"][0]
    assert "ODG Zeichnung mit Text: Kalium 5,4 mmol/l und Größe 1,82 m" in page["markdown"]
    assert page["x_extraction"]["method"] == "docling"
