from __future__ import annotations

import time

import pytest

from katdocextract.auth import check_key
from katdocextract.errors import ApiError
from katdocextract.filestore import FileStore
from katdocextract.signing import Signer


def test_signer_roundtrip_and_url_resolution() -> None:
    s = Signer(b"k")
    fid = "a" * 32
    exp = int(time.time()) + 60
    assert s.verify(fid, exp, s.sign(fid, exp))
    assert not s.verify(fid, exp + 1, s.sign(fid, exp))
    assert not s.verify("b" * 32, exp, s.sign(fid, exp))
    assert not s.verify(fid, exp, s.sign(fid, exp), now=exp + 1)
    for prefix in ("/v1", "", "/ocr", "/v1/ocr"):
        assert s.resolve_own_url(f"https://any-host{prefix}/files/{fid}/content?{s.query(fid, exp)}") == fid
    assert s.resolve_own_url(f"https://h/v1/files/{fid}/content") is None
    assert s.resolve_own_url(f"https://h/other/files/{fid}/content?{s.query(fid, exp)}") is None
    assert s.resolve_own_url(f"https://h/v1/files/{fid}/content/../x?{s.query(fid, exp)}") is None
    assert s.resolve_own_url(f"file:///v1/files/{fid}/content?{s.query(fid, exp)}") is None


def test_filestore_accounting() -> None:
    store = FileStore(ttl_s=60, max_total_bytes=10)
    a = store.put(b"12345", "a", "", "ocr")
    store.put(b"12345", "b", "", "ocr")
    with pytest.raises(ApiError) as exc:
        store.put(b"1", "c", "", "ocr")
    assert exc.value.status == 429
    assert store.delete(a.id) and not store.delete(a.id)
    assert (store.file_count, store.total_bytes) == (1, 5)
    store.put(b"12345", "c", "", "ocr")


def test_filestore_sweep() -> None:
    store = FileStore(ttl_s=60, max_total_bytes=100)
    f = store.put(b"x", "a", "", "ocr")
    store._files[f.id] = type(f)(**{**f.__dict__, "expires_at": time.time() - 1})
    assert store.sweep() == 1
    assert (store.file_count, store.total_bytes, store.expired_total) == (0, 0, 1)


def test_check_key() -> None:
    keys = frozenset({"alpha", "beta"})
    assert check_key("alpha", keys) and check_key("beta", keys)
    assert not check_key("alph", keys) and not check_key("", keys) and not check_key("alpha ", keys)


# ---------- metrics, path prefix, UI (milestone 7) ----------


def _metrics_text(app: object) -> str:
    from prometheus_client import generate_latest

    return generate_latest(app.state.services.metrics.registry).decode()  # type: ignore[attr-defined]


def test_metrics_count_requests_documents_and_errors_with_fixed_labels() -> None:
    import base64
    import re

    from fastapi.testclient import TestClient

    from katdocextract.app import create_app
    from tests.conftest import AUTH, make_settings

    app = create_app(make_settings())
    secret_name = "Mustermann_Max_Befund.txt"
    with TestClient(app) as c:
        url = "data:text/plain;base64," + base64.b64encode(b"Kalium 5,4 mmol/l").decode()
        doc = {"type": "document_url", "document_url": url, "document_name": secret_name}
        assert c.post("/v1/ocr", headers=AUTH, json={"document": doc}).status_code == 200
        assert c.post("/v1/ocr", json={"document": doc}).status_code == 401
        bad = {"type": "document_url", "document_url": "https://example.org/a.pdf"}
        assert c.post("/v1/ocr", headers=AUTH, json={"document": bad}).status_code == 400
        assert c.get("/v1/files/" + "0" * 32, headers=AUTH).status_code == 404
        assert c.get("/gibt/es/nicht/Mustermann").status_code == 404
        up = c.post(
            "/v1/files", headers=AUTH, files={"file": (secret_name, b"Text", "text/plain")}, data={"purpose": "ocr"}
        )
        file_id = up.json()["id"]
        text = _metrics_text(app)

    assert 'katdoc_http_requests_total{endpoint="ocr",status="200"} 1.0' in text
    assert 'katdoc_http_requests_total{endpoint="ocr",status="401"} 1.0' in text
    assert 'katdoc_http_requests_total{endpoint="other",status="404"} 1.0' in text
    assert 'katdoc_http_requests_total{endpoint="files_item",status="404"} 1.0' in text
    assert 'katdoc_documents_total{doc_type="text",outcome="ok"} 1.0' in text
    assert 'katdoc_errors_total{code="auth"} 1.0' in text and 'katdoc_errors_total{code="bad_url"} 1.0' in text
    assert 'katdoc_pages_total{method="passthrough"} 1.0' in text
    assert "katdoc_filestore_files 1.0" in text and 'katdoc_vlm_requests_total{outcome="ok"} 0.0' in text
    # Nothing that identifies a document, a file or a caller.
    assert "Mustermann" not in text and file_id not in text and "Kalium" not in text and "test-key" not in text
    label_names = set(re.findall(r'[{,]([a-z_]+)="', text))
    assert label_names <= {"endpoint", "status", "code", "doc_type", "outcome", "method", "kind", "warning", "le",
                           "version", "reason", "event"}  # fmt: skip


def test_metric_labels_fall_back_to_other() -> None:
    from katdocextract.metrics import Metrics, endpoint_label
    from katdocextract.pipeline.base import PageResult

    assert endpoint_label("/v1/ocr") == endpoint_label("/ocr") == "ocr"
    assert endpoint_label("/ocr/files/{file_id}/url") == endpoint_label("/files/{file_id}/url") == "files_url"
    assert endpoint_label("unmatched") == "other"
    m = Metrics()
    m.page_results([PageResult(0, "x", "vlm", warnings=["page_failed:budget_exceeded", "Mustermann, Max"])])
    m.document("Mustermann", 422, 0.1, 10, "Mustermann")
    m.pdf_kinds({"scanned": 2, "Mustermann": 1})
    from prometheus_client import generate_latest

    text = generate_latest(m.registry).decode()
    assert "Mustermann" not in text
    assert 'katdoc_warnings_total{warning="page_failed"} 1.0' in text and 'warning="other"} 1.0' in text
    assert 'katdoc_documents_total{doc_type="other",outcome="other"} 1.0' in text
    assert 'katdoc_pdf_pages_total{kind="scanned"} 2.0' in text


def test_every_warning_the_pipeline_can_emit_is_a_known_metric_label() -> None:
    import re
    from pathlib import Path

    from katdocextract.metrics import WARNINGS

    source = "\n".join(p.read_text(encoding="utf-8") for p in Path("src/katdocextract").rglob("*.py"))
    appended = set(re.findall(r'warnings\.(?:append|add)\(f?"([a-z_]+)', source)) | set(
        re.findall(r'_event\(f?"([a-z_]+)', source)
    )
    assert appended and appended <= WARNINGS, appended - WARNINGS


def test_metrics_server_serves_the_registry_and_stops() -> None:
    import socket
    import urllib.request

    from katdocextract.metrics import Metrics

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    m = Metrics()
    m.serve("127.0.0.1", port)
    try:
        body = urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5).read().decode()
        assert "katdoc_http_requests_total" in body
    finally:
        m.stop()
    with socket.socket() as s:
        assert s.connect_ex(("127.0.0.1", port)) != 0  # nobody is listening any more


def test_service_works_under_a_path_prefix_behind_a_proxy() -> None:
    from fastapi.testclient import TestClient

    from katdocextract.app import create_app
    from tests.conftest import AUTH, make_settings

    app = create_app(make_settings(public_base_url="https://ai.example.org/katdoc/"))
    # The proxy forwards with the internal host; both "prefix kept" and "prefix stripped" must work.
    with TestClient(app, base_url="http://katdoc:3001") as c:
        for prefix in ("/katdoc", ""):
            up = c.post(
                f"{prefix}/v1/files",
                headers=AUTH,
                files={"file": ("a.txt", b"Hallo Pfad", "text/plain")},
                data={"purpose": "ocr"},
            )
            assert up.status_code == 200
            file_id = up.json()["id"]
            signed = c.get(f"{prefix}/v1/files/{file_id}/url", headers=AUTH).json()["url"]
            assert signed.startswith(f"https://ai.example.org/katdoc/v1/files/{file_id}/content?")
            doc = {"type": "document_url", "document_url": signed}
            reply = c.post(f"{prefix}/v1/ocr", headers=AUTH, json={"document": doc})
            assert reply.status_code == 200 and reply.json()["pages"][0]["markdown"] == "Hallo Pfad"
            assert c.get(signed.replace("https://ai.example.org", "")).content == b"Hallo Pfad"
        assert c.get("/katdoc/health").status_code == 200
        assert c.get("/katdocfoo/health").status_code == 404
        foreign = {"type": "document_url", "document_url": signed.replace("/katdoc/", "/anderswo/")}
        assert c.post("/v1/ocr", headers=AUTH, json={"document": foreign}).status_code == 400


def test_ui_is_off_by_default_and_locked_down_when_on() -> None:
    from fastapi.testclient import TestClient

    from katdocextract.app import create_app
    from tests.conftest import make_settings

    with TestClient(create_app(make_settings())) as c:
        assert c.get("/ui").status_code == 404
    with TestClient(create_app(make_settings(enable_ui=True, public_base_url="https://x.example/katdoc"))) as c:
        page = c.get("/katdoc/ui")
        assert page.status_code == 200 and "text/html" in page.headers["content-type"]
        csp = page.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "unsafe-inline" not in csp and "frame-ancestors 'none'" in csp
        assert (
            "<script src=" in page.text
            and "<script>" not in page.text
            and "http" not in page.text.replace("http-equiv", "")
        )
        script = c.get("/ui/app.js")
        assert script.status_code == 200 and 'fetch("v1/ocr"' in script.text and "innerHTML" not in script.text
        assert "localStorage" not in script.text and "console." not in script.text
        assert c.get("/ui/app.css").status_code == 200
        assert c.get("/ui/..%2Fconfig.py").status_code == 404 and c.get("/ui/__init__.py").status_code == 404


def test_alerts_and_dashboard_only_use_metrics_that_exist() -> None:
    import json
    import re
    from pathlib import Path

    import yaml
    from fastapi.testclient import TestClient

    from katdocextract.app import create_app
    from tests.conftest import make_settings

    app = create_app(make_settings())
    with TestClient(app):
        text = _metrics_text(app)
    exported: set[str] = set()
    for name in re.findall(r"^# TYPE (\S+)", text, re.M):
        exported |= {name, f"{name}_total", f"{name}_bucket", f"{name}_count", f"{name}_sum"}
    assert all(name.startswith("katdoc_") for name in re.findall(r"^# TYPE (\S+)", text, re.M))

    rules = yaml.safe_load(Path("deploy/prometheus/alerts.yml").read_text(encoding="utf-8"))["groups"][0]["rules"]
    dashboard = json.loads(Path("deploy/grafana/katdocextract.json").read_text(encoding="utf-8"))
    expressions = [r["expr"] for r in rules] + [t["expr"] for p in dashboard["panels"] for t in p["targets"]]
    used = set(re.findall(r"katdoc_[a-z_]+", " ".join(expressions)))
    assert len(rules) >= 10 and len(dashboard["panels"]) >= 15
    assert used and used <= exported, used - exported
    assert all({"alert", "expr", "labels", "annotations"} <= set(r) for r in rules)


def test_overload_answers_with_retry_after() -> None:
    from katdocextract.errors import ApiError, _body

    assert _body(429, "overload", "x").headers["retry-after"] == "5"
    assert "retry-after" not in _body(400, "bad_request", "x").headers
    assert ApiError(429, "overload", "x").status == 429
