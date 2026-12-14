"""CSV as a Markdown table. Cells are copied as they are; nothing is parsed into numbers or dates."""

from __future__ import annotations

import csv
import io

from katdocextract.detect import Detected
from katdocextract.errors import unprocessable
from katdocextract.pipeline.base import PageResult
from katdocextract.pipeline.text import decode

_DELIMITERS = ",;\t|"


def _delimiter(text: str) -> str:
    sample = text[:20000]
    try:
        return csv.Sniffer().sniff(sample, delimiters=_DELIMITERS).delimiter
    except csv.Error:
        first = sample.split("\n", 1)[0]
        return max(_DELIMITERS, key=first.count) if any(d in first for d in _DELIMITERS) else ","


def _cell(value: str) -> str:
    return value.replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>").strip()


def extract_csv(data: bytes, detected: Detected, max_cells: int) -> list[PageResult]:
    text = decode(data, detected.encoding)
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(text)))
    except csv.Error:
        raise unprocessable("The CSV file could not be parsed.") from None
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        return [PageResult(index=0, markdown="", method="passthrough")]
    width = max(len(row) for row in rows)
    keep = max(2, max_cells // width)
    warnings = []
    lines = []
    for number, row in enumerate(rows[:keep]):
        cells = [_cell(c) for c in row] + [""] * (width - len(row))
        lines.append("| " + " | ".join(cells) + " |")
        if number == 0:
            lines.append("|" + " --- |" * width)
    markdown = "\n".join(lines)
    if len(rows) > keep:
        markdown += (
            f"\n\n> **Hinweis:** Tabelle gekürzt. {keep} von {len(rows)} Zeilen ausgegeben (Limit {max_cells} Zellen)."
        )
        warnings.append("table_truncated")
    return [PageResult(index=0, markdown=markdown, method="passthrough", warnings=warnings)]
