"""Prometheus metrics (`katdoc_*`), served on their own port.

Everything is recorded in the main process: workers only compute and hand results back, so the
multiprocess mode of prometheus_client is not needed. Label values come from fixed sets; anything
else is reported as "other". Never a label: file names, hashes, request ids, users, API keys, content.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Iterator
from typing import TYPE_CHECKING, Any
from wsgiref.simple_server import WSGIServer

from prometheus_client import CollectorRegistry, Counter, Histogram, start_http_server
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.registry import Collector

from katdocextract import __version__
from katdocextract.logging import log

if TYPE_CHECKING:
    from katdocextract.filestore import FileStore
    from katdocextract.services import Services

ENDPOINTS = {
    "/ocr": "ocr",
    "/files": "files_upload",
    "/files/{file_id}": "files_item",
    "/files/{file_id}/url": "files_url",
    "/files/{file_id}/content": "files_content",
    "/health": "health",
    "/ready": "health",
    "/ui": "ui",
}
DOC_TYPES = frozenset(
    {
        "pdf", "docx", "pptx", "xlsx", "legacy_office", "odf", "image", "email", "html", "epub", "text", "csv",
        "zip", "empty", "unknown",
    }
)  # fmt: skip
METHODS = frozenset({"docling", "vlm", "mixed", "passthrough", "none"})
PAGE_KINDS = frozenset({"digital", "mixed", "form", "scanned", "scanned_with_ocr_layer", "garbled", "empty"})
ERROR_CODES = frozenset(
    {
        "auth", "bad_request", "bad_url", "not_found", "method_not_allowed", "too_large", "unsupported_type",
        "invalid_document", "encrypted", "damaged", "too_many_pages", "overload", "timeout", "page_failed",
        "vlm_unavailable", "worker_crash", "internal", "http_error",
    }
)  # fmt: skip
# Warning codes as they appear in x_extraction.warnings, without the part after ":".
WARNINGS = frozenset(
    {
        "attachment_depth_exceeded", "attachment_failed", "attachment_unsupported", "attachments_omitted",
        "docling_failed_used_vlm", "embedded_image", "embedded_image_failed", "embedded_image_not_transcribed",
        "empty_output", "formula_without_cached_value", "orientation_unknown", "page_failed", "page_rotated",
        "partial_conversion", "repetition_loop", "retried_as_tiles", "scanner_ocr_layer_used", "sheet_truncated",
        "table_truncated", "text_coverage_low_used_vlm", "truncated", "vlm_unavailable_form_from_text_layer",
        "vlm_unavailable_used_ocr_layer",
    }
)  # fmt: skip
VLM_OUTCOMES = frozenset({"ok", "timeout", "connection_error", "http_429", "http_4xx", "http_5xx", "bad_response"})

_LATENCY = (0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 40, 80, 150, 300)


def _allowed(value: str, allowed: Iterable[str]) -> str:
    return value if value in allowed else "other"


def endpoint_label(route_template: str) -> str:
    """`/v1/files/{file_id}/url` and `/ocr/files/{file_id}/url` are the same endpoint."""
    path = route_template
    for prefix in ("/v1/ocr", "/v1", "/ocr"):
        if path.startswith(prefix + "/files"):
            path = path[len(prefix) :]
            break
    if path in ("/v1/ocr", "/ocr"):
        return "ocr"
    if path.startswith("/ui"):
        return "ui"
    return ENDPOINTS.get(path, "other")


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        r = self.registry
        self.requests = Counter(
            "katdoc_http_requests_total",
            "HTTP requests by endpoint and status code.",
            ["endpoint", "status"],
            registry=r,
        )
        self.request_seconds = Histogram(
            "katdoc_http_request_duration_seconds", "HTTP request duration.", ["endpoint"], buckets=_LATENCY, registry=r
        )
        self.errors = Counter("katdoc_errors_total", "Error responses by error code.", ["code"], registry=r)
        self.documents = Counter(
            "katdoc_documents_total",
            "Documents sent to /ocr by detected type and outcome.",
            ["doc_type", "outcome"],
            registry=r,
        )
        self.document_seconds = Histogram(
            "katdoc_document_duration_seconds",
            "Duration of successful extractions.",
            ["doc_type"],
            buckets=_LATENCY,
            registry=r,
        )
        self.document_bytes = Counter(
            "katdoc_document_bytes_total", "Bytes of documents sent to /ocr.", ["doc_type"], registry=r
        )
        self.pages = Counter("katdoc_pages_total", "Pages returned, by extraction method.", ["method"], registry=r)
        self.pages_failed = Counter("katdoc_pages_failed_total", "Pages returned without content.", registry=r)
        self.page_kinds = Counter("katdoc_pdf_pages_total", "PDF pages by classification.", ["kind"], registry=r)
        self.warnings = Counter(
            "katdoc_warnings_total",
            "Warnings reported in x_extraction, counted once per page.",
            ["warning"],
            registry=r,
        )
        self._server: tuple[WSGIServer, threading.Thread] | None = None

    # ---- recording ----

    def request(self, route_template: str, status: int, seconds: float, error_code: str | None) -> None:
        endpoint = endpoint_label(route_template)
        self.requests.labels(endpoint, str(status)).inc()
        self.request_seconds.labels(endpoint).observe(seconds)
        if status >= 400:
            self.errors.labels(_allowed(error_code or "internal", ERROR_CODES)).inc()

    def document(self, doc_type: str, status: int, seconds: float, size: int, error_code: str | None) -> None:
        label = _allowed(doc_type, DOC_TYPES)
        outcome = "ok" if status < 400 else _allowed(error_code or "internal", ERROR_CODES)
        self.documents.labels(label, outcome).inc()
        self.document_bytes.labels(label).inc(size)
        if status < 400:
            self.document_seconds.labels(label).observe(seconds)

    def page_results(self, pages: Iterable[Any]) -> None:
        for page in pages:
            self.pages.labels(_allowed(page.method, METHODS)).inc()
            if page.failed:
                self.pages_failed.inc()
            for code in {w.split(":", 1)[0] for w in page.warnings}:
                self.warnings.labels(_allowed(code, WARNINGS)).inc()

    def pdf_kinds(self, kinds: dict[str, int]) -> None:
        for kind, count in kinds.items():
            self.page_kinds.labels(_allowed(kind, PAGE_KINDS)).inc(count)

    # ---- state of long-lived objects, read at scrape time ----

    def watch(self, services: Services, filestore: FileStore) -> None:
        self.registry.register(_StateCollector(services, filestore))

    # ---- exposition ----

    def serve(self, host: str, port: int) -> None:
        if port:
            self._server = start_http_server(port, addr=host, registry=self.registry)
            log.info("metrics_listening", extra={"port": port})

    def stop(self) -> None:
        if self._server is not None:
            server, thread = self._server
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            self._server = None


class _StateCollector(Collector):
    def __init__(self, services: Services, filestore: FileStore) -> None:
        self.services = services
        self.filestore = filestore

    def collect(self) -> Iterator[Metric]:
        s, files = self.services, self.filestore
        info = GaugeMetricFamily("katdoc_build_info", "Version of the service.", labels=["version"])
        info.add_metric([__version__], 1)
        yield info

        vlm = s.vlm
        calls = CounterMetricFamily(
            "katdoc_vlm_requests", "Requests to the vision model by outcome.", labels=["outcome"]
        )
        for outcome in sorted(VLM_OUTCOMES):
            calls.add_metric([outcome], vlm.requests.get(outcome, 0))
        yield calls
        retries = CounterMetricFamily(
            "katdoc_vlm_retries", "Retried vision model requests by reason.", labels=["reason"]
        )
        for reason in sorted(VLM_OUTCOMES - {"ok", "http_4xx", "bad_response"}):
            retries.add_metric([reason], vlm.retries.get(reason, 0))
        yield retries
        tokens = CounterMetricFamily("katdoc_vlm_tokens", "Tokens reported by the vision model.", labels=["kind"])
        for kind in ("prompt", "completion", "reasoning"):
            tokens.add_metric([kind], vlm.tokens.get(kind, 0))
        yield tokens
        yield GaugeMetricFamily("katdoc_vlm_in_flight", "Vision model requests in progress.", value=vlm.inflight)
        yield GaugeMetricFamily("katdoc_vlm_waiting", "Vision model requests waiting for a slot.", value=vlm.waiting)
        yield GaugeMetricFamily("katdoc_vlm_concurrency_limit", "Configured VLM_CONCURRENCY.", value=vlm.concurrency)

        events = CounterMetricFamily(
            "katdoc_quality_events", "Fallbacks and corrections that may affect quality.", labels=["event"]
        )
        merged: dict[str, int] = {}
        for event, count in s.transcriber.quality_events.items():
            label = _allowed(event, WARNINGS)
            merged[label] = merged.get(label, 0) + count
        for label, count in sorted(merged.items()):
            events.add_metric([label], count)
        yield events

        pool = s.pool
        yield GaugeMetricFamily("katdoc_workers", "Configured worker processes.", value=pool.workers)
        yield GaugeMetricFamily("katdoc_workers_busy", "Worker jobs in progress.", value=pool.busy)
        yield GaugeMetricFamily("katdoc_worker_queue_depth", "Jobs waiting for a worker.", value=pool.waiting)
        yield GaugeMetricFamily(
            "katdoc_worker_queue_limit", "Queue depth at which requests get 429.", value=pool.max_queue
        )
        yield CounterMetricFamily("katdoc_worker_restarts", "Worker pool restarts after a crash.", value=pool.restarts)
        yield GaugeMetricFamily("katdoc_workers_ready", "1 when the worker pool is warmed up.", value=int(pool.ready))

        office = s.libreoffice
        yield GaugeMetricFamily("katdoc_libreoffice_busy", "LibreOffice conversions in progress.", value=office.busy)
        yield GaugeMetricFamily("katdoc_libreoffice_waiting", "Conversions waiting for a slot.", value=office.waiting)
        yield CounterMetricFamily(
            "katdoc_libreoffice_timeouts", "LibreOffice conversions that timed out.", value=office.timeouts
        )
        yield CounterMetricFamily(
            "katdoc_libreoffice_failures", "LibreOffice conversions that failed.", value=office.failures
        )

        yield GaugeMetricFamily("katdoc_filestore_files", "Files in the volatile store.", value=files.file_count)
        yield GaugeMetricFamily("katdoc_filestore_bytes", "Bytes in the volatile store.", value=files.total_bytes)
        yield GaugeMetricFamily(
            "katdoc_filestore_limit_bytes", "Capacity of the volatile store.", value=files.max_total_bytes
        )
        yield CounterMetricFamily(
            "katdoc_filestore_expired", "Files removed after their TTL.", value=files.expired_total
        )
