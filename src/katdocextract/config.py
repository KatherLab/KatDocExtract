from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    host: str = "0.0.0.0"  # noqa: S104 - container service
    port: int = 3001
    log_level: str = "INFO"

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

    # --- Response ---
    extended_response: bool = True

    # --- VLM (used from milestone 3 on) ---
    vlm_model: str = ""
    vlm_profile: str = ""

    @property
    def max_file_bytes(self) -> int:
        return self.max_file_mb * 1024 * 1024

    @property
    def filestore_max_bytes(self) -> int:
        return self.filestore_max_mb * 1024 * 1024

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
