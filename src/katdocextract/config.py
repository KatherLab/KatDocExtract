from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    host: str = "0.0.0.0"  # noqa: S104 - container service
    port: int = 3001
    log_level: str = "INFO"
    # External address when served behind a reverse proxy under a path, e.g. https://ai.example.org/katdoc.
    # Requests are accepted with and without that path; signed links are issued below it.
    public_base_url: str = ""
    # Prometheus metrics on their own port (not behind the API key; do not expose publicly). 0 = off.
    metrics_port: int = Field(default=9464, ge=0, le=65535)
    metrics_host: str = "0.0.0.0"  # noqa: S104 - container service
    enable_ui: bool = False

    # --- Auth ---
    api_keys: str = ""
    api_keys_file: Path | None = None
    allow_no_auth: bool = False

    # --- Volatile file store ---
    signing_secret: str = ""
    file_ttl_s: int = Field(default=900, gt=0)
    filestore_max_mb: int = Field(default=512, gt=0)

    # --- Input limits ---
    max_file_mb: int = Field(default=50, gt=0)
    max_pages: int = Field(default=300, gt=0)

    # --- Workers ---
    docling_workers: int = Field(default=4, ge=0)
    worker_queue_max: int = Field(default=64, gt=0)

    # --- LibreOffice (legacy formats) ---
    libreoffice_cmd: str = ""
    libreoffice_timeout_s: float = Field(default=60, gt=0)
    libreoffice_concurrency: int = Field(default=4, gt=0)

    # --- Office extraction ---
    embedded_image_min_px: int = Field(default=300, gt=0)
    include_speaker_notes: bool = True
    max_sheet_cells: int = Field(default=5000, gt=0)
    table_html_for_spans: bool = True

    # --- Containers: e-mail attachments and ZIP archives ---
    attachment_max_depth: int = Field(default=2, ge=0)
    max_attachments: int = Field(default=50, gt=0)
    allow_zip: bool = False
    zip_max_entries: int = Field(default=100, gt=0)
    zip_max_total_mb: int = Field(default=200, gt=0)
    zip_max_ratio: int = Field(default=100, gt=0)

    # --- Figures ---
    describe_figures: bool = False

    # --- PDF ---
    render_dpi: int = Field(default=200, ge=72, le=600)
    trust_scanner_ocr_layer: bool = False
    orientation_detection: bool = True
    pdf_min_text_coverage: float = Field(default=0.95, ge=0, le=1)
    docling_device: str = "cpu"  # cpu | cuda | mps | auto
    docling_threads: int = Field(default=0, ge=0)  # per worker; 0 = cores / workers, at most 4
    docling_artifacts_path: Path | None = None

    # --- Limits ---
    request_budget_s: float = Field(default=270, gt=0)

    # --- Response ---
    extended_response: bool = True

    # --- VLM (OpenAI-compatible chat completions; the only outgoing connection) ---
    vlm_base_url: str = ""
    vlm_api_key: str = ""
    vlm_model: str = ""
    vlm_profile: str = ""
    vlm_reasoning_effort: str = "none"  # sent top-level; empty = do not send
    vlm_extra_body: dict[str, Any] = Field(default_factory=dict)
    vlm_concurrency: int = Field(default=8, gt=0)
    vlm_request_concurrency: int = Field(default=6, gt=0)
    vlm_timeout_s: float = Field(default=120, gt=0)
    vlm_max_tokens: int = Field(default=8192, gt=0)
    vlm_max_retries: int = Field(default=2, ge=0)
    vlm_retry_backoff_s: float = Field(default=0.5, ge=0)
    max_image_edge_px: int = Field(default=2048, ge=256)
    ocr_prompt_file: Path | None = None

    @property
    def docling_threads_effective(self) -> int:
        if self.docling_threads:
            return self.docling_threads
        cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
        # More threads than cores per worker makes the workers fight each other.
        return max(1, min(4, cores // max(1, self.docling_workers)))

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024

    @property
    def filestore_max_bytes(self) -> int:
        return self.filestore_max_mb * 1024 * 1024

    @property
    def public_path(self) -> str:
        """Path part of PUBLIC_BASE_URL without trailing slash ("" when served at the root)."""
        from urllib.parse import urlsplit

        return urlsplit(self.public_base_url).path.rstrip("/")

    @property
    def model_label(self) -> str:
        return self.vlm_profile or self.vlm_model or "katdocextract"

    def load_api_keys(self) -> frozenset[str]:
        keys = [k.strip() for k in self.api_keys.split(",")]
        if self.api_keys_file is not None:
            keys += [line.strip() for line in self.api_keys_file.read_text().splitlines()]
        return frozenset(k for k in keys if k and not k.startswith("#"))

    def load_signing_secret(self) -> bytes:
        # Without a configured secret the key is random per process: signed URLs then die with
        # the process, exactly like the RAM-only files they point to.
        return self.signing_secret.encode() if self.signing_secret else secrets.token_bytes(32)


@lru_cache
def get_settings() -> Settings:
    return Settings()
