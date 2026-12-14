"""Metrics that compare extracted Markdown with the ground truth.

Both sides go through the same normalisation: Markdown and HTML syntax and whitespace do not
count, characters do. Nothing is "forgiven" beyond that: 5.4 is not 5,4 and "–" is not "-".
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass

from rapidfuzz.distance import Levenshtein

_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_HTML_TAG = re.compile(r"</?[a-zA-Z][^<>]*>")
_HTML_TABLE = re.compile(r"<table\b.*?</table>", re.DOTALL | re.IGNORECASE)
_HTML_ROW = re.compile(r"<tr\b.*?</tr>", re.DOTALL | re.IGNORECASE)
_HTML_CELL = re.compile(r"<t[dh]\b([^>]*)>(.*?)</t[dh]>", re.DOTALL | re.IGNORECASE)
_COLSPAN = re.compile(r'colspan\s*=\s*"?(\d+)', re.IGNORECASE)
_PIPE = re.compile(r"(?<!\\)\|")
_LEAD = re.compile(r"^\s*(#{1,6}\s+|>\s?|[-*+]\s+)?([•◦▪]\s*)?")  # heading, quote, list marker; printed bullets

# Units that are scored together with their number ("5,4 mmol/l" is one token).
UNITS = {
    "mmol/l", "µmol/l", "mg/dl", "g/dl", "ng/l", "ng/ml", "pg/ml", "µg/l", "mg/l", "mU/l", "U/l", "/nl",
    "mmHg", "°C", "kg", "g", "mg", "µg", "ml", "l", "m", "cm", "mm", "%", "IE", "ml/min/1,73", "ml/24", "ml/d",
    "Tage", "h", "min", "dpi",
}  # fmt: skip
_NUMBER = re.compile(r"(?<![\w.,/-])(?:[<>≤≥±]\s?)?\d+(?:[.,:/-]\d+)*(?![\w])")
_WORD = re.compile(r"[^\W_]+(?:[.,/-][^\W_]+)*")


def clean_inline(text: str) -> str:
    text = text.replace("<br>", " ").replace("<br/>", " ")
    text = html.unescape(_HTML_TAG.sub(" ", text))
    text = text.replace("\\|", "|").replace("**", "").replace("`", "")
    return " ".join(unicodedata.normalize("NFC", text).split())


def normalize(markdown: str) -> str:
    """Plain text of a Markdown document, one space between everything."""
    lines = []
    for line in markdown.replace("\r\n", "\n").split("\n"):
        if _TABLE_RULE.match(line) and "-" in line:
            continue
        line = _LEAD.sub("", line)
        if line.lstrip().startswith("|"):
            line = _PIPE.sub(" ", line)
        lines.append(line)
    return clean_inline("\n".join(lines))


def blocks(markdown: str) -> list[str]:
    """Paragraph-level units in order (a table counts as one)."""
    return [b for b in (normalize(part) for part in re.split(r"\n\s*\n", markdown)) if b]


def tables(markdown: str) -> list[list[list[str]]]:
    """All tables of a document as rows of cell texts, from pipe syntax and from HTML."""
    found: list[list[list[str]]] = []
    for match in _HTML_TABLE.finditer(markdown):
        rows = []
        for row in _HTML_ROW.findall(match.group(0)):
            cells: list[str] = []
            for attrs, content in _HTML_CELL.findall(row):
                span = _COLSPAN.search(attrs)
                cells += [clean_inline(content)] + [""] * (int(span.group(1)) - 1 if span else 0)
            if cells:
                rows.append(cells)
        if rows:
            found.append(rows)
    current: list[list[str]] = []
    for line in [*_HTML_TABLE.sub("", markdown).split("\n"), ""]:
        stripped = line.strip()
        if stripped.startswith("|"):
            if not _TABLE_RULE.match(stripped):
                current.append([clean_inline(c) for c in _PIPE.split(stripped.strip("|"))])
        elif current:
            found.append(current)
            current = []
    return found


def _cells(markdown: str) -> Counter[tuple[str, int, str]]:
    """Every non-empty cell as (first cell of its row, column, text): position without table numbering."""
    out: Counter[tuple[str, int, str]] = Counter()
    for table in tables(markdown):
        for row in table:
            for column, cell in enumerate(row):
                if cell:
                    out[(row[0], column, cell)] += 1
    return out


def numbers(text: str) -> Counter[str]:
    """Number tokens of normalised text, each joined with a directly following unit."""
    out: Counter[str] = Counter()
    for match in _NUMBER.finditer(text):
        token = re.sub(r"\s+", "", match.group(0))
        rest = text[match.end() : match.end() + 16].lstrip()
        unit = rest.split(" ", 1)[0].rstrip(".,;:)") if rest and text[match.end() : match.end() + 1] == " " else ""
        out[f"{token} {unit}" if unit in UNITS else token] += 1
    return out


def _overlap(a: Counter, b: Counter) -> int:  # type: ignore[type-arg]
    return sum(min(count, b[key]) for key, count in a.items())


def _lis(values: list[int]) -> int:
    import bisect

    tails: list[int] = []
    for value in values:
        i = bisect.bisect_left(tails, value)
        if i == len(tails):
            tails.append(value)
        else:
            tails[i] = value
    return len(tails)


@dataclass
class Scores:
    cer: float  # character error rate
    wer: float  # word error rate
    number_fidelity: float  # share of ground-truth number tokens found exactly
    numbers_total: int
    numbers_missing: int
    numbers_extra: int  # number tokens in the output that the ground truth does not have
    table_f1: float | None  # None: no tables in the ground truth
    reading_order: float  # 1.0 = all blocks present and in order
    hallucination: float  # share of output words that occur nowhere in the ground truth
    chars: int

    def as_dict(self) -> dict[str, float | int | None]:
        return asdict(self)


def score(output: str, truth: str) -> Scores:
    out, gt = normalize(output), normalize(truth)
    out_words, gt_words = out.split(), gt.split()
    out_numbers, gt_numbers = numbers(out), numbers(gt)
    total = sum(gt_numbers.values())
    matched = _overlap(gt_numbers, out_numbers)

    gt_cells, out_cells = _cells(truth), _cells(output)
    table_f1 = None
    if gt_cells:
        hit = _overlap(gt_cells, out_cells)
        precision = hit / max(1, sum(out_cells.values()))
        recall = hit / sum(gt_cells.values())
        table_f1 = 2 * precision * recall / (precision + recall) if hit else 0.0

    # Where does each ground-truth block start in the output? Blocks that repeat (running headers,
    # table headers) are matched to their next occurrence, so that repetition is not misread as disorder.
    positions: list[int] = []
    gt_blocks = blocks(truth)
    for block in gt_blocks:
        key = block[:40]
        at = out.find(key, positions[-1] + 1 if positions else 0)
        if at < 0:
            at = out.find(key)
        if at >= 0:
            positions.append(at)
    order = _lis(positions) / len(gt_blocks) if gt_blocks else 1.0

    vocabulary = {w.lower() for w in _WORD.findall(gt)}
    produced = [w.lower() for w in _WORD.findall(out)]
    invented = sum(1 for w in produced if w not in vocabulary)

    return Scores(
        cer=Levenshtein.distance(out, gt) / max(1, len(gt)),
        wer=Levenshtein.distance(out_words, gt_words) / max(1, len(gt_words)),
        number_fidelity=matched / total if total else 1.0,
        numbers_total=total,
        numbers_missing=total - matched,
        numbers_extra=sum(out_numbers.values()) - _overlap(out_numbers, gt_numbers),
        table_f1=table_f1,
        reading_order=order,
        hallucination=invented / len(produced) if produced else 0.0,
        chars=len(gt),
    )
