from __future__ import annotations

import base64
import io
from typing import Any

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from katdocextract.app import create_app
from katdocextract.vlm.output import INCOMPLETE_MARKER
from katdocextract.vlm.profiles import load_profile
from tests import fixtures_gen as gen
from tests.conftest import AUTH, make_settings
from tests.mock_vlm import MockVlm, completion

VLM = {"vlm_base_url": "http://vlm.internal/v1", "vlm_model": "test-model", "vlm_retry_backoff_s": 0.0}


def app(mock: MockVlm, **overrides: Any) -> TestClient:
    return TestClient(create_app(make_settings(**{**VLM, **overrides}), vlm_transport=mock))


def page_image(size: tuple[int, int] = (800, 1000), fmt: str = "PNG", **save: Any) -> bytes:
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    draw.text((40, 40), "Befund: Kalium 5,4 mmol/l", fill="black")
    draw.text((40, size[1] - 60), "Seite 1", fill="black")
    buf = io.BytesIO()
    img.save(buf, fmt, **save)
    return buf.getvalue()


def ocr(client: TestClient, data: bytes, kind: str = "image_url"):
    url = "data:image/jpeg;base64," + base64.b64encode(data).decode()
    return client.post("/v1/ocr", headers=AUTH, json={"document": {"type": kind, kind: url}})


def test_request_shape() -> None:
    mock = MockVlm("# Befund\n\nKalium 5,4 mmol/l")
    with app(mock, vlm_api_key="sk-vlm", vlm_extra_body={"top_k": 20}) as c:
        body = ocr(c, page_image()).json()
    page = body["pages"][0]
    assert page["markdown"] == "# Befund\n\nKalium 5,4 mmol/l"
    assert page["x_extraction"]["method"] == "vlm"
    assert page["dimensions"] == {"dpi": 72, "height": 1000, "width": 800}
    assert body["model"] == "test-model"

    payload = mock.payloads[0]
    assert payload["model"] == "test-model" and payload["temperature"] == 0 and payload["max_tokens"] == 8192
    assert payload["reasoning_effort"] == "none"  # top-level, not in chat_template_kwargs
    assert payload["top_k"] == 20 and "chat_template_kwargs" not in payload
    assert [m["role"] for m in payload["messages"]] == ["system", "user"]
    assert "wortgetreu" in payload["messages"][0]["content"]
    image_part, text_part = payload["messages"][1]["content"]
    assert image_part["image_url"]["url"].startswith("data:image/png;base64,")
    assert text_part["type"] == "text"


def test_reasoning_effort_can_be_omitted_or_changed() -> None:
    for value, expected in (("", None), ("low", "low")):
        mock = MockVlm()
        with app(mock, vlm_reasoning_effort=value) as c:
            ocr(c, page_image())
        assert mock.payloads[0].get("reasoning_effort") == expected


def test_profile_deepseek_has_no_model_logic_in_core() -> None:
    mock = MockVlm("<|ref|>title<|/ref|><|det|>[[1,2,3,4]]<|/det|>\n# Befund")
    with app(mock, vlm_profile="deepseek-ocr-2") as c:
        body = ocr(c, page_image()).json()
    assert body["pages"][0]["markdown"] == "# Befund"
    assert body["model"] == "deepseek-ocr-2"
    payload = mock.payloads[0]
    assert [m["role"] for m in payload["messages"]] == ["user"]
    assert payload["messages"][0]["content"][1]["text"] == "<|grounding|>Convert the document to markdown."
    assert "reasoning_effort" not in payload and payload["vllm_xargs"]["ngram_size"] == 30
    assert load_profile(make_settings(vlm_profile="deepseek-ocr-2")).orientation_prompt == ""


def test_profile_precedence_and_unknown_profile() -> None:
    assert load_profile(make_settings(vlm_profile="deepseek-ocr-2")).reasoning_effort == ""
    assert (
        load_profile(make_settings(vlm_profile="deepseek-ocr-2", vlm_reasoning_effort="low")).reasoning_effort == "low"
    )
    assert load_profile(make_settings(vlm_profile="qwen4", vlm_extra_body={"top_k": 5})).extra_body == {"top_k": 5}
    with pytest.raises(RuntimeError, match="Unknown VLM_PROFILE"):
        load_profile(make_settings(vlm_profile="nope"))


def test_think_tags_and_reasoning_tokens_are_handled() -> None:
    mock = MockVlm(lambda *_: completion("<think>hm</think>Befund", reasoning_tokens=77))
    with app(mock) as c:
        assert ocr(c, page_image()).json()["pages"][0]["markdown"] == "Befund"
        assert c.app.state.services.vlm.tokens["reasoning"] == 77  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "failure", [httpx.Response(500), httpx.Response(429), httpx.ReadTimeout("t"), httpx.ConnectError("c")]
)
def test_retries_then_success(failure: Any) -> None:
    mock = MockVlm(lambda n, *_: failure if n <= 2 else "Befund")
    with app(mock) as c:
        assert ocr(c, page_image()).json()["pages"][0]["markdown"] == "Befund"
        assert sum(c.app.state.services.vlm.retries.values()) == 2  # type: ignore[attr-defined]
    assert len(mock.payloads) == 3


def test_no_retry_on_client_error_and_all_pages_failed_is_error() -> None:
    mock = MockVlm(lambda *_: httpx.Response(400, json={"error": "GEHEIM bad request"}))
    with app(mock) as c:
        r = ocr(c, page_image())
    assert len(mock.payloads) == 1
    assert r.status_code == 500 and "GEHEIM" not in r.text


def test_partial_failure_returns_document_with_marker() -> None:
    buf = io.BytesIO()
    frames = [Image.new("RGB", (400, 500), c) for c in ("white", "lightgray", "white")]
    for f in frames:
        ImageDraw.Draw(f).text((20, 20), "Seite", fill="black")
    frames[0].save(buf, "TIFF", save_all=True, append_images=frames[1:], dpi=(200, 200))
    # The gray page fails for good; the others succeed.
    mock = MockVlm(lambda _n, img, _p: httpx.Response(500) if img.getpixel((0, 0))[0] < 250 else "Seite ok")
    with app(mock) as c:
        body = ocr(c, buf.getvalue()).json()
    pages = body["pages"]
    assert [p["index"] for p in pages] == [0, 1, 2]
    assert pages[0]["markdown"] == "Seite ok" and pages[2]["markdown"] == "Seite ok"
    assert pages[1]["markdown"] == "[Seite konnte nicht verarbeitet werden]"
    assert pages[1]["x_extraction"]["warnings"] == ["page_failed:http_5xx"]
    assert pages[0]["dimensions"]["dpi"] == 200


def test_loop_is_retried_as_tiles_then_cut() -> None:
    loop = "Kopf\n" + "Der Patient wurde entlassen.\n" * 40
    # First answer loops; the retry in two halves works.
    mock = MockVlm(lambda n, *_: loop if n == 1 else f"Hälfte {n}")
    with app(mock) as c:
        page = ocr(c, page_image()).json()["pages"][0]
    assert len(mock.payloads) == 3
    assert mock.images[1].height < mock.images[0].height  # halves, not the same image again
    assert page["markdown"] in ("Hälfte 2\n\nHälfte 3", "Hälfte 3\n\nHälfte 2")
    assert page["x_extraction"]["warnings"] == ["retried_as_tiles"]

    # Loops again in the halves: cut after the first repetition and mark.
    mock = MockVlm(lambda n, *_: f"Kopf {n}\n" + "Der Patient wurde entlassen.\n" * 40)
    with app(mock) as c:
        page = ocr(c, page_image()).json()["pages"][0]
    assert len(mock.payloads) == 3
    assert page["markdown"].count("Der Patient wurde entlassen.") == 2  # once per half
    assert page["markdown"].endswith(INCOMPLETE_MARKER)
    assert "repetition_loop" in page["x_extraction"]["warnings"]


def test_truncated_output_is_marked() -> None:
    mock = MockVlm(lambda *_: completion("Befund ohne Ende", finish_reason="length"))
    with app(mock) as c:
        page = ocr(c, page_image()).json()["pages"][0]
    assert page["markdown"] == f"Befund ohne Ende\n\n{INCOMPLETE_MARKER}"
    assert page["x_extraction"]["warnings"] == ["truncated"]


def test_empty_answer_retried_once_only_for_non_blank_pages() -> None:
    mock = MockVlm(lambda n, *_: "" if n == 1 else "Befund")
    with app(mock) as c:
        assert ocr(c, page_image()).json()["pages"][0]["markdown"] == "Befund"
    assert len(mock.payloads) == 2

    mock = MockVlm("")
    with app(mock) as c:
        page = ocr(c, page_image()).json()["pages"][0]
        assert page["markdown"] == "" and page["x_extraction"]["warnings"] == ["empty_output"]
        blank = io.BytesIO()
        Image.new("RGB", (600, 800), "white").save(blank, "PNG")
        before = len(mock.payloads)
        page = ocr(c, blank.getvalue()).json()["pages"][0]
    assert page["markdown"] == "" and page["x_extraction"]["warnings"] == []
    assert len(mock.payloads) == before  # a blank page never reaches the model


def test_model_stating_no_text_is_an_empty_page_without_retry() -> None:
    mock = MockVlm("[KEIN TEXT]")
    with app(mock) as c:
        page = ocr(c, page_image()).json()["pages"][0]
    assert page["markdown"] == "" and page["x_extraction"]["warnings"] == []
    assert len(mock.payloads) == 1


def test_image_formats_orientation_and_scaling() -> None:
    mock = MockVlm()
    with app(mock) as c:
        # EXIF orientation 6 = rotate 90° clockwise to display upright.
        exif = Image.Exif()
        exif[0x0112] = 6
        assert ocr(c, page_image((1000, 600), "JPEG", exif=exif, quality=95)).status_code == 200
        assert mock.images[-1].size == (600, 1000)
        # Large images are scaled down, small ones never up.
        ocr(c, page_image((3000, 4000)))
        assert max(mock.images[-1].size) == 2048
        ocr(c, page_image((300, 200)))
        assert mock.images[-1].size == (300, 200)
        for fmt in ("WEBP", "BMP", "GIF", "HEIF"):
            assert ocr(c, page_image((500, 600), fmt)).status_code == 200, fmt
        # Transparent PNG is flattened onto white, not black.
        rgba = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
        buf = io.BytesIO()
        rgba.save(buf, "PNG")
        ocr(c, buf.getvalue())
        assert mock.images[-1].convert("RGB").getpixel((5, 5)) == (255, 255, 255)


def test_long_image_is_tiled_and_stitched() -> None:
    # Every tile reports the line at its top and bottom edge; neighbours share the seam line.
    img = Image.new("RGB", (800, 4000), "white")
    draw = ImageDraw.Draw(img)
    for y in range(0, 4000, 100):
        draw.text((40, y + 40), f"Zeile {y // 100}", fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")

    mock = MockVlm(lambda n, *_: f"Kachel {n}")
    with app(mock) as c:
        page = ocr(c, buf.getvalue()).json()["pages"][0]
    assert len(mock.payloads) == 4
    assert all(1000 < t.height * (800 / t.width) < 1300 for t in mock.images)  # overlapping quarters
    assert page["markdown"].count("Kachel") == 4


def test_jpeg_is_used_for_photos_when_smaller() -> None:
    import random

    rng = random.Random(1)  # noqa: S311
    noisy = Image.frombytes("RGB", (600, 800), bytes(rng.getrandbits(8) for _ in range(600 * 800 * 3)))
    buf = io.BytesIO()
    noisy.save(buf, "JPEG", quality=95)
    mock = MockVlm()
    with app(mock) as c:
        ocr(c, buf.getvalue())
    assert mock.payloads[0]["messages"][1]["content"][0]["image_url"]["url"].startswith("data:image/jpeg")


def test_small_print_on_a_large_page_is_not_mistaken_for_blank() -> None:
    img = Image.new("RGB", (3300, 4677), "white")  # A4 at 400 dpi
    ImageDraw.Draw(img).text((3000, 4500), "S. 2", fill="black")  # tiny page number only
    buf = io.BytesIO()
    img.save(buf, "PNG")
    mock = MockVlm("S. 2")
    with app(mock) as c:
        assert ocr(c, buf.getvalue()).json()["pages"][0]["markdown"] == "S. 2"


def test_pixel_bomb_and_damaged_image() -> None:
    from PIL import Image as PILImage

    mock = MockVlm()
    with app(mock) as c:
        old = PILImage.MAX_IMAGE_PIXELS
        PILImage.MAX_IMAGE_PIXELS = 100_000
        try:
            assert ocr(c, page_image((1000, 1000))).status_code == 413
        finally:
            PILImage.MAX_IMAGE_PIXELS = old
        assert ocr(c, b"\x89PNG\r\n\x1a\n" + b"GEHEIM" * 50).status_code == 422
    assert mock.payloads == []


def test_concurrency_limits() -> None:
    buf = io.BytesIO()
    frames = [Image.new("RGB", (300, 400), "white") for _ in range(12)]
    for f in frames:
        ImageDraw.Draw(f).text((20, 20), "Seite", fill="black")
    frames[0].save(buf, "TIFF", save_all=True, append_images=frames[1:])
    mock = MockVlm()
    with app(mock, vlm_concurrency=8, vlm_request_concurrency=3) as c:
        assert len(ocr(c, buf.getvalue()).json()["pages"]) == 12
    assert mock.max_inflight == 3
    with app(mock, max_pages=5) as c:
        assert ocr(c, buf.getvalue()).status_code == 422


def test_without_vlm_images_are_503() -> None:
    with TestClient(create_app(make_settings())) as c:
        r = ocr(c, page_image())
        assert r.status_code == 503 and r.json()["error"]["code"] == "vlm_unavailable"


def test_embedded_office_images_are_transcribed_in_place() -> None:
    mock = MockVlm("SCAN Radiologischer Befund\n\nHerzgröße 14,2 cm")
    with app(mock) as c:
        page = ocr(c, gen.docx(), "document_url").json()["pages"][0]
    md = page["markdown"]
    assert len(mock.payloads) == 1  # the logo-sized image is never sent
    assert (
        md.index("VOR_BILD")
        < md.index("SCAN Radiologischer Befund")
        < md.index("Herzgröße 14,2 cm")
        < md.index("NACH_BILD")
    )
    assert page["x_extraction"] == {**page["x_extraction"], "method": "mixed", "warnings": []}

    mock = MockVlm(lambda *_: httpx.Response(503))
    with app(mock) as c:
        r = ocr(c, gen.docx(), "document_url")
    page = r.json()["pages"][0]
    assert r.status_code == 200  # the text of the letter is still delivered
    assert "[Bild: Text nicht transkribiert]" in page["markdown"]
    assert page["x_extraction"]["warnings"] == ["embedded_image_failed:http_5xx"]


def test_ready_includes_vlm() -> None:
    mock = MockVlm()
    with app(mock) as c:
        assert c.get("/ready").json()["components"]["vlm"] is True
        mock.models_ok = False
        c.app.state.services.vlm._ready = (0.0, False)  # type: ignore[attr-defined]
        r = c.get("/ready")
        assert r.status_code == 503 and r.json()["components"]["vlm"] is False


def test_logs_do_not_contain_model_output(log_output: io.StringIO) -> None:
    mock = MockVlm("GEHEIM Diagnose F32.1\n" * 40)
    with app(mock) as c:
        ocr(c, page_image())
    logs = log_output.getvalue()
    assert "quality_event" in logs and "repetition_loop" in logs
    assert "GEHEIM" not in logs and "F32.1" not in logs and "wortgetreu" not in logs


def test_figures_without_text_are_described_only_when_enabled() -> None:
    mock = MockVlm("[KEIN TEXT]")
    with app(mock) as c:
        md = ocr(c, gen.docx(), "document_url").json()["pages"][0]["markdown"]
    assert mock.describe_calls == 0 and "Abbildung" not in md

    with app(mock, describe_figures=True) as c:
        md = ocr(c, gen.docx(), "document_url").json()["pages"][0]["markdown"]
    assert mock.describe_calls == 1
    assert (
        md.index("VOR_BILD") < md.index("> **Abbildung:** Ein Balkendiagramm mit vier Balken.") < md.index("NACH_BILD")
    )

    with app(mock, describe_figures=True) as c:  # the same for a picture sent on its own
        assert (
            ocr(c, page_image()).json()["pages"][0]["markdown"]
            == "> **Abbildung:** Ein Balkendiagramm mit vier Balken."
        )

    mock = MockVlm("SCAN Text im Bild")  # a picture with text is transcribed, never described
    with app(mock, describe_figures=True) as c:
        md = ocr(c, gen.docx(), "document_url").json()["pages"][0]["markdown"]
    assert mock.describe_calls == 0 and "SCAN Text im Bild" in md and "Abbildung" not in md
