"""Structured JSON logging. Only metadata is ever logged: never content, never file names."""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import sys
import time
from typing import Any

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_STD = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        out.update({k: v for k, v in record.__dict__.items() if k not in _STD})
        if record.exc_info and record.exc_info[0] is not None:
            # Class name only: exception messages can quote document content.
            out["error_class"] = record.exc_info[0].__name__
        return json.dumps(out, ensure_ascii=False, default=str)


def setup_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    handler._katdoc = True  # type: ignore[attr-defined]
    root = logging.getLogger()
    # Replace only our own handler so repeated app creation (tests) does not stack or clobber others.
    root.handlers[:] = [h for h in root.handlers if not getattr(h, "_katdoc", False)] + [handler]
    root.setLevel(level.upper())
    # uvicorn's access log would print query strings (signatures); we log requests ourselves.
    logging.getLogger("uvicorn.access").disabled = True
    # Third-party loggers that print URLs or samples of what they process stay at WARNING.
    for noisy in (
        "httpx",
        "httpx2",
        "httpcore",
        "httpcore2",
        "openai",
        "charset_normalizer",
        "docling",
        "docling_core",
        "docling_ibm_models",
        "transformers",
        "PIL",
        "multipart",
        "python_multipart",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def content_hash(data: bytes) -> str:
    """Short hash prefix to correlate log lines for one document without identifying it."""
    return hashlib.sha256(data).hexdigest()[:8]


log = logging.getLogger("katdocextract")
