from __future__ import annotations

from dataclasses import dataclass, field

from katdocextract.config import Settings
from katdocextract.libreoffice import LibreOffice
from katdocextract.metrics import Metrics
from katdocextract.vlm.client import VlmClient
from katdocextract.vlm.ocr import Transcriber
from katdocextract.workers import WorkerPool


@dataclass
class Services:
    """Long-lived collaborators of the pipeline, created once at startup."""

    settings: Settings
    pool: WorkerPool
    libreoffice: LibreOffice
    vlm: VlmClient
    transcriber: Transcriber
    libreoffice_ok: bool = False
    metrics: Metrics = field(default_factory=Metrics)
