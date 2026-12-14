from __future__ import annotations

import base64

from fastapi.testclient import TestClient

from katdocextract.app import create_app
from tests.conftest import AUTH, make_settings


def _ocr(client: TestClient, data: bytes, mime: str = "application/octet-stream", **extra: object):
    url = f"data:{mime};base64," + base64.b64encode(data).decode()
    return client.post(
        "/v1/ocr", headers=AUTH, json={"document": {"type": "document_url", "document_url": url}, **extra}
    )


def test_text_is_passed_through_verbatim(client: TestClient) -> None:
    text = "Befund:  Hb 13,4 g/dl\n\tunverändert   (Tipfehler bleibt)\n"
    assert _ocr(client, text.encode()).json()["pages"][0]["markdown"] == text


def test_latin1_and_utf16_are_decoded(client: TestClient) -> None:
    text = "Größe 1,82 m, Übelkeit, Maßnahme, Kreatinin erhöht, Gefäße unauffällig, Prüfung der Nierenfunktion"
    assert _ocr(client, text.encode("cp1252")).json()["pages"][0]["markdown"] == text
    assert _ocr(client, text.encode("utf-16")).json()["pages"][0]["markdown"] == text
    assert _ocr(client, b"\xef\xbb\xbf" + text.encode()).json()["pages"][0]["markdown"] == text


def test_json_and_xml_are_fenced(client: TestClient) -> None:
    assert _ocr(client, b'{"a": "```"}').json()["pages"][0]["markdown"] == '````json\n{"a": "```"}\n````'
    assert _ocr(client, b'<?xml version="1.0"?><a/>').json()["pages"][0]["markdown"].startswith("```xml\n")


def test_empty_unknown_and_zip(client: TestClient) -> None:
    assert _ocr(client, b"").status_code == 422
    assert _ocr(client, bytes(range(256)) * 8).status_code == 415
    assert _ocr(client, b"PK\x05\x06" + b"\x00" * 18).status_code == 415


def test_pages_filter_and_unknown_fields(client: TestClient) -> None:
    assert _ocr(client, b"abc", pages=[0], unknown_field={"x": 1}, table_format="html").status_code == 200
    assert _ocr(client, b"abc", pages=[5]).status_code == 400


def test_bad_requests(client: TestClient) -> None:
    for doc in (
        {"type": "nope"},
        {"type": "document_url"},
        {"type": "file"},
        {"type": "document_url", "document_url": "data:text/plain,not-base64"},
    ):
        assert client.post("/v1/ocr", headers=AUTH, json={"document": doc}).status_code == 400
    assert client.post("/v1/ocr", headers=AUTH, json={}).status_code == 400
    assert client.post("/v1/ocr", headers=AUTH, content=b"{not json").status_code == 400


def test_extended_response_can_be_disabled() -> None:
    with TestClient(create_app(make_settings(extended_response=False))) as client:
        assert _ocr(client, b"abc").json()["pages"][0]["x_extraction"] is None


def test_health_needs_no_auth(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").status_code == 200
