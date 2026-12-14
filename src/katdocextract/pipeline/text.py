"""Pass-through for formats that already are text: nothing is interpreted or rewritten."""

from __future__ import annotations

from katdocextract.detect import Detected, DocType
from katdocextract.errors import unprocessable
from katdocextract.pipeline.base import PageResult

_FENCE_LANG = {DocType.JSON: "json", DocType.XML: "xml"}


def decode(data: bytes, encoding: str | None) -> str:
    for candidate in ("utf-8-sig", encoding):
        if candidate is None:
            continue
        try:
            return data.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
    raise unprocessable("Text encoding could not be determined.")


def _fence(text: str, lang: str) -> str:
    # The fence must be longer than any backtick run inside the content.
    longest = run = 0
    for ch in text:
        run = run + 1 if ch == "`" else 0
        longest = max(longest, run)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{lang}\n{text.rstrip(chr(10))}\n{ticks}"


def extract_text(data: bytes, detected: Detected) -> list[PageResult]:
    text = decode(data, detected.encoding).replace("\r\n", "\n").replace("\r", "\n")
    lang = _FENCE_LANG.get(detected.type)
    return [PageResult(index=0, markdown=_fence(text, lang) if lang else text, method="passthrough")]
