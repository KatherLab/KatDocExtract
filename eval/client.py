"""How the eval tools talk to the service: in-process (default) or over HTTP to a deployment."""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class Reply:
    status: int
    body: dict[str, Any]
    seconds: float
    vlm_calls: int | None  # None when unknown (remote service)


class Target:
    """`url=None` runs the app in this process with the settings from the environment / .env."""

    def __init__(self, url: str | None = None, api_key: str = "", timeout: float = 600.0) -> None:
        self.url = url
        self._services = None
        if url:
            import httpx2

            self._http: Any = httpx2.Client(base_url=url.rstrip("/"), timeout=timeout, trust_env=False)
            self._headers = {"Authorization": f"Bearer {api_key}"}
        else:
            import os
            from pathlib import Path

            # Same rule as in the container: no connections except to the VLM endpoint.
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("METRICS_PORT", "0")
            models = Path(__file__).parent.parent / "models"
            if models.is_dir():
                os.environ.setdefault("DOCLING_ARTIFACTS_PATH", str(models))

            from fastapi.testclient import TestClient

            from katdocextract.app import create_app
            from katdocextract.config import Settings

            settings = Settings()
            if not settings.load_api_keys():
                settings = settings.model_copy(update={"allow_no_auth": True})
            keys = sorted(settings.load_api_keys())
            self._headers = {"Authorization": f"Bearer {keys[0]}"} if keys else {}
            self._http = TestClient(create_app(settings))
            self._http.__enter__()
            self._services = self._http.app.state.services
            self.settings = settings

    def close(self) -> None:
        if self._services is not None:
            self._http.__exit__(None, None, None)
        else:
            self._http.close()

    @property
    def description(self) -> dict[str, Any]:
        if self._services is None:
            return {"target": "remote"}
        s = self.settings
        return {
            "target": "in-process",
            "vlm_model": s.vlm_model,
            "vlm_profile": s.vlm_profile or "default",
            "render_dpi": s.render_dpi,
            "max_image_edge_px": s.max_image_edge_px,
            "trust_scanner_ocr_layer": s.trust_scanner_ocr_layer,
            "orientation_detection": s.orientation_detection,
            "docling_workers": s.docling_workers,
        }

    def _vlm_calls(self) -> int | None:
        return None if self._services is None else sum(self._services.vlm.requests.values())

    def ocr(self, data: bytes, name: str) -> Reply:
        url = "data:application/octet-stream;base64," + base64.b64encode(data).decode()
        payload = {"document": {"type": "document_url", "document_url": url, "document_name": name}}
        before = self._vlm_calls()
        started = time.perf_counter()
        response = self._http.post("/v1/ocr", json=payload, headers=self._headers)
        seconds = time.perf_counter() - started
        after = self._vlm_calls()
        try:
            body = response.json()
        except ValueError:
            body = {}
        calls = None if before is None or after is None else after - before
        return Reply(response.status_code, body if isinstance(body, dict) else {}, seconds, calls)
