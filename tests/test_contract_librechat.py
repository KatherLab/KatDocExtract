"""Contract tests mirroring LibreChat's Mistral OCR client call by call.

Source: packages/api/src/files/mistral/crud.ts (LibreChat main, commit bb784041205e, read 2026-12-14).

- uploadDocumentToMistral: POST {baseURL}/files, multipart, field `purpose=ocr` appended before `file`
- getSignedUrl:            GET  {baseURL}/files/{id}/url?expiry=24
- performOCR:              POST baseURL.endsWith('/ocr') ? baseURL : `${baseURL}/ocr`
                           body {model, image_limit: 0, include_image_base64: false, document: {type, [type]: url}}
- deleteMistralFile:       DELETE {baseURL}/files/{id}  (also after a failure)
- processOCRResult:        reads pages[].markdown and pages[].images[].image_base64; empty pages => error
- azure_mistral_ocr:       performOCR only, url = `data:${mimetype || 'image/jpeg'};base64,...`
- getDocumentType:         image_url if mimetype starts with "image" or name matches png|jpe?g|gif|bmp|webp|tiff?
"""

from __future__ import annotations

import base64

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH

BASE_URLS = ["/v1", "", "/v1/ocr", "/ocr"]
TEXT = "Arztbrief\n\nKalium 5,4 mmol/l, Kreatinin 88 µmol/l, Temperatur 38,2 °C\n"


def _ocr_url(base_url: str) -> str:
    return base_url if base_url.endswith("/ocr") else f"{base_url}/ocr"


def _perform_ocr(client: TestClient, base_url: str, url: str, document_type: str = "document_url"):
    return client.post(
        _ocr_url(base_url),
        headers=AUTH,
        json={
            "model": "mistral-ocr-latest",
            "image_limit": 0,
            "include_image_base64": False,
            "document": {"type": document_type, document_type: url},
        },
    )


def _process_ocr_result(result: dict) -> str:
    """Port of LibreChat's processOCRResult."""
    assert result and result.get("pages"), "LibreChat treats an empty pages list as an error"
    text = ""
    for i, page in enumerate(result["pages"]):
        if len(result["pages"]) > 1:
            text += f"# PAGE {i + 1}\n"
        text += page["markdown"] + "\n\n"
        for image in page.get("images") or []:
            image.get("image_base64")
    return text


@pytest.mark.parametrize("base_url", BASE_URLS)
def test_mistral_ocr_strategy_four_calls(client: TestClient, base_url: str) -> None:
    # 1) upload
    upload = client.post(
        f"{base_url}/files",
        headers=AUTH,
        data={"purpose": "ocr"},
        files={"file": ("Mustermann_Max_Arztbrief.txt", TEXT.encode(), "text/plain")},
    )
    assert upload.status_code == 200, upload.text
    file_id = upload.json()["id"]

    # 2) signed URL
    signed = client.get(f"{base_url}/files/{file_id}/url?expiry=24", headers=AUTH)
    assert signed.status_code == 200, signed.text
    url = signed.json()["url"]
    assert url.startswith("http://katdoc.internal:3001" + base_url + "/files/")

    # 3) OCR with the signed URL sent back (must be served from the store, not fetched)
    ocr = _perform_ocr(client, base_url, url)
    assert ocr.status_code == 200, ocr.text
    assert _process_ocr_result(ocr.json()) == TEXT + "\n\n"

    # 4) delete
    deleted = client.delete(f"{base_url}/files/{file_id}", headers=AUTH)
    assert deleted.status_code == 200
    assert client.get(f"{base_url}/files/{file_id}", headers=AUTH).status_code == 404
    # The signed URL dies with the file.
    assert _perform_ocr(client, base_url, url).status_code == 404


@pytest.mark.parametrize("base_url", BASE_URLS)
def test_azure_strategy_data_url(client: TestClient, base_url: str) -> None:
    data_url = "data:text/plain;base64," + base64.b64encode(TEXT.encode()).decode()
    ocr = _perform_ocr(client, base_url, data_url)
    assert ocr.status_code == 200, ocr.text
    assert _process_ocr_result(ocr.json()) == TEXT + "\n\n"


def test_azure_strategy_wrong_mimetype_fallback(client: TestClient) -> None:
    """LibreChat falls back to image/jpeg and may then send type=image_url for a non-image file."""
    data_url = "data:image/jpeg;base64," + base64.b64encode(TEXT.encode()).decode()
    ocr = _perform_ocr(client, "/v1", data_url, document_type="image_url")
    assert ocr.status_code == 200, ocr.text
    assert ocr.json()["pages"][0]["markdown"] == TEXT


def test_delete_after_failed_ocr(client: TestClient) -> None:
    upload = client.post(
        "/v1/files", headers=AUTH, data={"purpose": "ocr"}, files={"file": ("x.bin", b"\x00\x01\x02\x03" * 64)}
    )
    file_id = upload.json()["id"]
    url = client.get(f"/v1/files/{file_id}/url?expiry=24", headers=AUTH).json()["url"]
    assert _perform_ocr(client, "/v1", url).status_code == 415
    assert client.delete(f"/v1/files/{file_id}", headers=AUTH).status_code == 200


def test_response_shape_matches_mistral(client: TestClient) -> None:
    data_url = "data:text/plain;base64," + base64.b64encode(TEXT.encode()).decode()
    body = _perform_ocr(client, "/v1", data_url).json()
    assert set(body) == {"model", "pages", "usage_info", "document_annotation"}
    page = body["pages"][0]
    assert page["index"] == 0 and page["images"] == []
    assert body["usage_info"] == {"pages_processed": 1, "doc_size_bytes": len(TEXT.encode())}
    # Extra field, tolerated by LibreChat (it only reads markdown and images).
    assert page["x_extraction"]["method"] == "passthrough"
