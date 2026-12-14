from __future__ import annotations

from dataclasses import dataclass

from katdocextract.config import Settings
from katdocextract.libreoffice import LibreOffice
from katdocextract.workers import WorkerPool


@dataclass
class Services:
    """Long-lived collaborators of the pipeline, created once at startup."""

    settings: Settings
    pool: WorkerPool
    libreoffice: LibreOffice
    libreoffice_ok: bool = False
