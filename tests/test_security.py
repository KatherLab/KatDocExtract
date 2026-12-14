from __future__ import annotations

import base64
import io
import json
import time

import pytest
from fastapi.testclient import TestClient

from katdocextract.app import create_app
from katdocextract.signing import Signer
from tests.conftest import AUTH, make_settings

SECRET_TEXT = "GEHEIMER-INHALT Diagnose F32.1 Patient Erika Musterfrau"
SECRET_NAME = "Musterfrau_Erika_1960-02-01.txt"


def _ocr(client: TestClient, document: dict, headers: dict | None = AUTH):
    return client.post("/v1/ocr", headers=headers or {}, json={"model": "m", "document": document})


def _upload(client: TestClient, data: bytes = SECRET_TEXT.encode(), name: str = SECRET_NAME) -> str:
    r = client.post("/v1/files", headers=AUTH, data={"purpose": "ocr"}, files={"file": (name, data)})
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": "Basic dGVzdA=="}, {"Authorization": "Bearer "}],
)
def test_missing_or_wrong_key(client: TestClient, headers: dict) -> None:
    assert _ocr(client, {"type": "file", "file_id": "x"}, headers=headers or None).status_code == 401
    assert client.post("/v1/files", headers=headers, files={"file": ("a.txt", b"a")}).status_code == 401
    assert client.get("/v1/files/abc", headers=headers).status_code == 401
    assert client.get("/v1/files/abc/url", headers=headers).status_code == 401
    assert client.delete("/v1/files/abc", headers=headers).status_code == 401


def test_second_key_works(client: TestClient) -> None:
    assert client.get("/v1/files/abc", headers={"Authorization": "Bearer test-key-2"}).status_code == 404


def test_refuses_to_start_without_keys() -> None:
    with pytest.raises(RuntimeError, match="No API keys"):
        create_app(make_settings(api_keys=""))
    create_app(make_settings(api_keys="", allow_no_auth=True))


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/report.pdf",
        "http://169.254.169.254/latest/meta-data/",
        "http://localhost:3001/v1/files/" + "a" * 32 + "/content",
        "file:///etc/passwd",
        "ftp://example.com/x",
    ],
)
def test_foreign_urls_rejected_without_fetch(client: TestClient, url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    def deny(*_a: object, **_k: object) -> None:
        raise AssertionError("the service tried to open a network connection")

    monkeypatch.setattr(socket.socket, "connect", deny)
    for doc in ({"type": "document_url", "document_url": url}, {"type": "image_url", "image_url": {"url": url}}):
        r = _ocr(client, doc)
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "bad_url"


def test_tampered_and_expired_signature(client: TestClient) -> None:
    file_id = _upload(client)
    url = client.get(f"/v1/files/{file_id}/url", headers=AUTH).json()["url"]
    assert _ocr(client, {"type": "document_url", "document_url": url}).status_code == 200

    tampered = url[:-1] + ("0" if url[-1] != "0" else "1")
    assert _ocr(client, {"type": "document_url", "document_url": tampered}).status_code == 400
    assert client.get(tampered.replace("http://katdoc.internal:3001", "")).status_code == 403

    # Extending the expiry invalidates the signature.
    extended = url.replace("expires=", "expires=9")
    assert _ocr(client, {"type": "document_url", "document_url": extended}).status_code == 400

    signer: Signer = client.app.state.signer  # type: ignore[attr-defined]
    past = int(time.time()) - 5
    expired = f"http://katdoc.internal:3001/v1/files/{file_id}/content?{signer.query(file_id, past)}"
    assert _ocr(client, {"type": "document_url", "document_url": expired}).status_code == 400
    assert client.get(f"/v1/files/{file_id}/content?{signer.query(file_id, past)}").status_code == 403

    other = Signer(b"another-secret")
    forged = f"http://katdoc.internal:3001/v1/files/{file_id}/content?{other.query(file_id, int(time.time()) + 60)}"
    assert _ocr(client, {"type": "document_url", "document_url": forged}).status_code == 400


def test_content_download_needs_signature_not_key(client: TestClient) -> None:
    file_id = _upload(client)
    assert client.get(f"/v1/files/{file_id}/content", headers=AUTH).status_code == 400
    url = client.get(f"/v1/files/{file_id}/url", headers=AUTH).json()["url"]
    r = client.get(url.replace("http://katdoc.internal:3001", ""))
    assert r.status_code == 200 and r.content == SECRET_TEXT.encode()


def test_file_ttl_expiry() -> None:
    with TestClient(create_app(make_settings(file_ttl_s=1))) as client:
        file_id = _upload(client)
        assert client.get(f"/v1/files/{file_id}", headers=AUTH).status_code == 200
        time.sleep(1.2)
        assert client.get(f"/v1/files/{file_id}", headers=AUTH).status_code == 404
        store = client.app.state.filestore  # type: ignore[attr-defined]
        assert store.file_count == 0 and store.total_bytes == 0 and store.expired_total == 1


def test_upload_too_large_and_store_full() -> None:
    with TestClient(create_app(make_settings(max_file_mb=1, filestore_max_mb=1))) as client:
        big = b"a" * (1024 * 1024 + 1)
        r = client.post("/v1/files", headers=AUTH, files={"file": ("a.txt", big)})
        assert r.status_code == 413
        ok = b"a" * (700 * 1024)
        assert client.post("/v1/files", headers=AUTH, files={"file": ("a.txt", ok)}).status_code == 200
        assert client.post("/v1/files", headers=AUTH, files={"file": ("b.txt", ok)}).status_code == 429
        data_url = "data:text/plain;base64," + base64.b64encode(big).decode()
        assert _ocr(client, {"type": "document_url", "document_url": data_url}).status_code == 413
        huge = "data:text/plain;base64," + "A" * (3 * 1024 * 1024)
        assert _ocr(client, {"type": "document_url", "document_url": huge}).status_code == 413


def test_validation_error_does_not_echo_input(client: TestClient) -> None:
    r = client.post("/v1/ocr", headers=AUTH, json={"document": {"document_url": SECRET_TEXT}, "pages": SECRET_TEXT})
    assert r.status_code == 400
    assert "GEHEIM" not in r.text and "Musterfrau" not in r.text


def test_logs_and_errors_never_contain_names_or_content(client: TestClient, log_output: io.StringIO) -> None:
    file_id = _upload(client)
    client.get(f"/v1/files/{file_id}", headers=AUTH)
    url = client.get(f"/v1/files/{file_id}/url", headers=AUTH).json()["url"]
    _ocr(client, {"type": "document_url", "document_url": url})
    _ocr(client, {"type": "file", "file_id": file_id})
    data_url = "data:text/plain;base64," + base64.b64encode(SECRET_TEXT.encode()).decode()
    _ocr(client, {"type": "document_url", "document_url": data_url, "document_name": SECRET_NAME})
    bad = _upload(client, b"\x00\x01\x02 Musterfrau GEHEIM" * 50, "Musterfrau_scan.bin")
    err = _ocr(client, {"type": "file", "file_id": bad})
    assert err.status_code == 415
    client.delete(f"/v1/files/{file_id}", headers=AUTH)
    client.get("/v1/files/does-not-exist-Musterfrau", headers=AUTH)

    logs = log_output.getvalue()
    lines = [json.loads(line) for line in logs.splitlines() if line.startswith("{")]
    assert {"request", "file_uploaded", "ocr_done", "file_deleted"} <= {line["event"] for line in lines}
    for needle in ("Musterfrau", "GEHEIM", "F32.1", "Erika", "sig=", base64.b64encode(b"GEHEIMER").decode()[:10]):
        assert needle not in logs, f"log output leaks {needle!r}"
        assert needle not in err.text
    assert all(line["request_id"] != "-" for line in lines if line["event"] in ("request", "ocr_done"))
