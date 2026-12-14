from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Method = Literal["docling", "vlm", "mixed", "passthrough", "none"]

FAILED_PAGE_MARKER = "[Seite konnte nicht verarbeitet werden]"


@dataclass
class PageResult:
    index: int
    markdown: str
    method: Method
    duration_ms: int = 0
    warnings: list[str] = field(default_factory=list)
    dpi: int | None = None
    width: int | None = None
    height: int | None = None
    failed: bool = False
