from __future__ import annotations

import json
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from katdocextract.logging import log, request_id_var
from katdocextract.metrics import Metrics


class RequestGuard:
    """Pure ASGI middleware: request id, body size cap (also for chunked uploads), metadata-only access log."""

    def __init__(
        self, app: ASGIApp, max_body_bytes: int, metrics: Metrics | None = None, public_path: str = ""
    ) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.metrics = metrics
        self.public_path = public_path

    @staticmethod
    async def _reject(send: Send, request_id: str) -> None:
        detail = "Request body too large."
        body = json.dumps({"detail": detail, "error": {"code": "too_large", "message": detail}}).encode()
        headers = [(b"content-type", b"application/json"), (b"x-request-id", request_id.encode())]
        await send({"type": "http.response.start", "status": 413, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # Behind a proxy that keeps the path prefix (/katdoc/v1/ocr), route as if it had been stripped.
        prefix = self.public_path
        if prefix and (scope["path"] == prefix or scope["path"].startswith(prefix + "/")):
            scope = dict(scope)
            scope["path"] = scope["path"][len(prefix) :] or "/"
            scope["raw_path"] = scope["path"].encode()
        request_id = uuid.uuid4().hex[:16]
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        received = 0
        status = 500
        rejected = False

        async def guarded_receive() -> Message:
            nonlocal received, rejected, status
            message = await receive()
            if message["type"] == "http.request" and not rejected:
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    # Answer right here and tell the app the client is gone. Raising instead would be
                    # caught by FastAPI's body parser and turned into a 400.
                    rejected = True
                    status = 413
                    await self._reject(send, request_id)
            return {"type": "http.disconnect"} if rejected else message

        async def tracking_send(message: Message) -> None:
            nonlocal status
            if rejected:
                return
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        error_class = None
        try:
            await self.app(scope, guarded_receive, tracking_send)
        except Exception as exc:
            if not rejected:  # after a rejection the app only sees a disconnect; that is expected
                error_class = type(exc).__name__
                raise
        finally:
            route = scope.get("route")
            state = scope.get("state", {})
            extra = {
                "method": scope["method"],
                # Route template, not the raw path: no ids, no query strings.
                "route": getattr(route, "path", "unmatched"),
                "status": status,
                "duration_ms": int((time.perf_counter() - started) * 1000),
                "request_bytes": received,
            }
            if "doc_type" in state:
                extra["doc_type"] = state["doc_type"]
            if error_class:
                extra["error_class"] = error_class
            log.info("request", extra=extra)
            if self.metrics is not None:
                seconds = time.perf_counter() - started
                code = "too_large" if rejected else state.get("error_code")
                self.metrics.request(extra["route"], status, seconds, code)
                if "doc_type" in state:
                    self.metrics.document(state["doc_type"], status, seconds, state.get("doc_bytes", 0), code)
            request_id_var.reset(token)
