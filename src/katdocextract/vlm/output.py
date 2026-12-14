"""Checks on model output: only clean-up that removes wrapper noise, never a change to the content."""

from __future__ import annotations

import re
from collections.abc import Iterable

INCOMPLETE_MARKER = "[OCR unvollständig]"
NO_TEXT_SENTINEL = "[KEIN TEXT]"  # what the prompt asks the model to answer for an image without text

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN = re.compile(r"^.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"^```[a-zA-Z]*[ \t]*\n(.*?)\n?```\s*$", re.DOTALL)
_INTRO = re.compile(
    r"^(here is|here's|here are|sure|certainly|of course|okay|ok|the transcription|transcription|"
    r"hier ist|hier sind|gerne|natürlich|klar|die transkription|transkription)\b[^\n]{0,160}:\s*$",
    re.IGNORECASE,
)
_RUN_ON = re.compile(r"(.{12,300}?)\1{9,}", re.DOTALL)


def clean(text: str, strip_patterns: Iterable[re.Pattern[str]] = ()) -> str:
    """Remove reasoning remnants, a wrapping code fence, an introductory sentence and profile tags."""
    text = _THINK.sub("", text)
    if "</think>" in text.lower():
        text = _THINK_OPEN.sub("", text, count=1)
    for pattern in strip_patterns:
        text = pattern.sub("", text)
    text = text.strip()
    fenced = _FENCE.match(text)
    if fenced and "```" not in fenced.group(1):
        text = fenced.group(1).strip()
    first, sep, rest = text.partition("\n")
    if sep and rest.strip() and _INTRO.match(first.strip()):
        text = rest.strip()
        fenced = _FENCE.match(text)
        if fenced and "```" not in fenced.group(1):
            text = fenced.group(1).strip()
    if text.strip("`*_ .") == NO_TEXT_SENTINEL:
        return ""
    return text


def _alnum(line: str) -> int:
    return sum(ch.isalnum() for ch in line)


def find_loop(text: str, truncated: bool = False) -> int | None:
    """Detect a repetition loop. Returns the character offset after the first copy of the repeated unit.

    Legitimate documents repeat too (empty form rows, identical table lines), so the thresholds are
    high and halve only when the model also ran into its token limit.
    """
    scale = 2 if truncated else 1
    lines = text.split("\n")
    stripped = [line.strip() for line in lines]
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)

    n = len(lines)
    for period in range(1, 9):
        i = 0
        while i + 2 * period <= n:
            unit = stripped[i : i + period]
            if not any(unit):
                i += 1
                continue
            reps = 1
            while stripped[i + reps * period : i + (reps + 1) * period] == unit:
                reps += 1
            content = sum(_alnum(line) for line in unit)
            needed = (8 if content >= 8 else 40) // scale
            if reps >= needed:
                return min(offsets[i + period], len(text))
            i += max(1, (reps - 1) * period) if reps > 1 else 1

    tail_start = max(0, len(text) - 6000)
    match = _RUN_ON.search(text, tail_start)
    if match and _alnum(match.group(1)) >= 4:
        return match.start() + len(match.group(1))
    return None


def join_tiles(parts: list[str]) -> str:
    """Join transcriptions of overlapping tiles, dropping lines repeated across the seam."""
    result: list[str] = []
    for part in parts:
        new = part.split("\n")
        if result:
            max_overlap = min(len(result), len(new), 12)
            for size in range(max_overlap, 0, -1):
                tail = [line.strip() for line in result[-size:]]
                head = [line.strip() for line in new[:size]]
                if tail == head and any(_alnum(line) >= 3 for line in head):
                    new = new[size:]
                    break
            if not any(line.strip() for line in new):
                continue
            result.append("")
        result.extend(new)
    return "\n".join(result).strip()
