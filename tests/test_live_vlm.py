"""Opt-in tests against a real vision model. Synthetic documents only.

KATDOC_LIVE_VLM_URL=http://localhost:9931/v1 KATDOC_LIVE_VLM_MODEL=<model> uv run pytest tests/test_live_vlm.py -s
"""

from __future__ import annotations

import base64
import io
import os
import random
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from katdocextract.app import create_app
from tests import fixtures_gen as gen
from tests.conftest import AUTH, make_settings

URL = os.environ.get("KATDOC_LIVE_VLM_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="KATDOC_LIVE_VLM_URL not set")

NUMBERS = ["13,4", "5,4", "< 0,5", "88", "38,2", "12,0", "16,0", "3,5", "5,1", "36,5", "1,82", "84,5", "135/85"]
UNITS = ["g/dl", "mmol/l", "mg/dl", "µmol/l", "°C", "mmHg"]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def letter_page() -> Image.Image:
    """A4 at 200 dpi: letterhead, paragraph, lab table."""
    img = Image.new("RGB", (1654, 2339), "white")
    d = ImageDraw.Draw(img)
    d.text((150, 120), "Universitätsklinikum Musterstadt · Klinik für Innere Medizin", font=_font(34), fill="black")
    d.text((150, 260), "Arztbrief", font=_font(52), fill="black")
    y = 380
    for line in (
        "Sehr geehrte Frau Kollegin,",
        "wir berichten über Herrn Max Mustermann, geb. 01.02.1960, der sich vom",
        "03.04.2026 bis 09.04.2026 in unserer stationären Behandlung befand.",
        "Größe 1,82 m, Gewicht 84,5 kg, RR 135/85 mmHg, Übelkeit ≥ 3 Tage.",
    ):
        d.text((150, y), line, font=_font(32), fill="black")
        y += 52
    y += 60
    d.text((150, y), "Labor", font=_font(40), fill="black")
    y += 80
    xs = [150, 520, 760, 1040, 1500]
    for row in gen.LAB:
        for x, value in zip(xs, row, strict=False):
            d.text((x + 14, y + 12), value, font=_font(30), fill="black")
        d.line([(xs[0], y), (xs[-1], y)], fill="black", width=2)
        y += 60
    d.line([(xs[0], y), (xs[-1], y)], fill="black", width=2)
    for x in xs:
        d.line([(x, y - 60 * len(gen.LAB)), (x, y)], fill="black", width=2)
    d.text((150, y + 80), "Mit freundlichen kollegialen Grüßen", font=_font(32), fill="black")
    return img


def degrade(img: Image.Image) -> bytes:
    """Noisy, slightly skewed scan with JPEG artefacts."""
    rng = random.Random(7)  # noqa: S311
    img = img.rotate(2.0, expand=True, fillcolor="white", resample=Image.Resampling.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(0.8))
    noise = Image.frombytes("L", img.size, bytes(rng.getrandbits(8) for _ in range(img.width * img.height)))
    img = Image.blend(img, Image.merge("RGB", (noise, noise, noise)), 0.12)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=55)
    return buf.getvalue()


def png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    settings = make_settings(
        vlm_base_url=URL,
        vlm_model=os.environ.get("KATDOC_LIVE_VLM_MODEL", ""),
        vlm_profile=os.environ.get("KATDOC_LIVE_VLM_PROFILE", "default"),
        vlm_timeout_s=300,
    )
    with TestClient(create_app(settings)) as c:
        yield c


def run(client: TestClient, data: bytes, label: str) -> dict:
    url = "data:application/octet-stream;base64," + base64.b64encode(data).decode()
    started = time.perf_counter()
    r = client.post("/v1/ocr", headers=AUTH, json={"document": {"type": "document_url", "document_url": url}})
    assert r.status_code == 200, r.text
    page = r.json()["pages"][0]
    vlm = client.app.state.services.vlm  # type: ignore[attr-defined]
    print(f"\n===== {label}: {time.perf_counter() - started:.1f} s, warnings={page['x_extraction']['warnings']}")
    print(f"tokens={dict(vlm.tokens)} requests={dict(vlm.requests)}")
    print(page["markdown"])
    return page


def check_numbers(markdown: str, minimum: float) -> None:
    found = [n for n in NUMBERS + UNITS if n in markdown]
    missing = sorted(set(NUMBERS + UNITS) - set(found))
    print(f"numbers/units found: {len(found)}/{len(NUMBERS + UNITS)}, missing: {missing}")
    assert len(found) / len(NUMBERS + UNITS) >= minimum, missing


def test_clean_page(client: TestClient) -> None:
    page = run(client, png(letter_page()), "clean 200 dpi")
    md = page["markdown"]
    check_numbers(md, 1.0)
    assert "Mustermann" in md and "Übelkeit" in md and "Größe" in md
    assert not md.startswith("```") and "<think>" not in md
    assert client.app.state.services.vlm.tokens["reasoning"] == 0  # type: ignore[attr-defined]


def test_degraded_scan(client: TestClient) -> None:
    page = run(client, degrade(letter_page()), "noisy skewed JPEG")
    check_numbers(page["markdown"], 0.9)


def test_blank_page_yields_nothing(client: TestClient) -> None:
    page = run(client, png(Image.new("RGB", (1654, 2339), "white")), "blank")
    assert page["markdown"] == ""


def test_picture_without_text(client: TestClient) -> None:
    img = Image.new("RGB", (800, 600), "white")
    d = ImageDraw.Draw(img)
    d.ellipse((100, 100, 500, 500), fill="steelblue")
    d.rectangle((450, 250, 750, 550), fill="darkorange")
    page = run(client, png(img), "shapes, no text")
    assert len(page["markdown"]) <= len("[Abbildung]")


def test_docx_with_embedded_scan(client: TestClient) -> None:
    page = run(client, gen.docx(), "docx with embedded image")
    md = page["markdown"]
    assert page["x_extraction"]["method"] == "mixed"
    assert md.index("VOR_BILD") < md.index("SCAN Befund") < md.index("NACH_BILD")
