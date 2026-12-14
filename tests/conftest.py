from __future__ import annotations

import io
import logging
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from katdocextract.app import create_app
from katdocextract.config import Settings
from katdocextract.logging import JsonFormatter

API_KEY = "test-key-1"
AUTH = {"Authorization": f"Bearer {API_KEY}"}


# Docling's layout and table models. In the container they are baked into the image.
MODELS = next(
    (p for p in (os.environ.get("DOCLING_ARTIFACTS_PATH", ""), "models", "spikes/.models") if p and Path(p).is_dir()),
    None,
)
needs_models = pytest.mark.skipif(MODELS is None, reason="Docling models not available (scripts/download_models.py)")


def make_settings(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "docling_artifacts_path": MODELS,
        "api_keys": f"{API_KEY}, test-key-2",
        "signing_secret": "unit-test-secret",
        "metrics_port": 0,
        "docling_workers": 0,  # in-process: fast startup; the real pool has its own test
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[arg-type]


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings), base_url="http://katdoc.internal:3001") as c:
        yield c


@pytest.fixture
def log_output() -> Iterator[io.StringIO]:
    """Everything the service logs, formatted exactly as in production."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.setLevel(logging.DEBUG)
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    yield stream
    root.removeHandler(handler)
    root.setLevel(old_level)
