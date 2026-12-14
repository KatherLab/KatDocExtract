from __future__ import annotations

import re

import pytest

from katdocextract.vlm.output import clean, find_loop, join_tiles


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Befund", "Befund"),
        ("<think>ich überlege</think>\nBefund", "Befund"),
        ("überlege noch</think>Befund", "Befund"),
        ("```markdown\n# Titel\n\nText\n```", "# Titel\n\nText"),
        ("```\nText\n```", "Text"),
        ("Here is the transcription:\n\n# Titel", "# Titel"),
        ("Hier ist die Transkription des Dokuments:\n```markdown\nText\n```", "Text"),
        ("Sure! Here is the text:\nText", "Text"),
    ],
)
def test_clean_removes_wrappers(raw: str, expected: str) -> None:
    assert clean(raw) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Hier ist der Befund: unauffällig",  # content that merely starts like an intro
        "Diagnose:\nHypertonie",  # a heading-like first line is content
        "Text\n```python\nprint(1)\n```\nmehr",  # code block inside the document stays
        "Kalium 5,4 mmol/l  (Tipfehler bleibt)",
    ],
)
def test_clean_never_touches_content(text: str) -> None:
    assert clean(text) == text


def test_clean_applies_profile_patterns() -> None:
    patterns = (re.compile(r"<\|ref\|>.*?<\|/ref\|>", re.DOTALL), re.compile(r"<\|det\|>.*?<\|/det\|>", re.DOTALL))
    assert clean("<|ref|>text<|/ref|><|det|>[[1,2,3,4]]<|/det|>\nBefund", patterns) == "Befund"


def test_find_loop_repeated_line() -> None:
    text = "Kopf\n" + "Der Patient wurde entlassen.\n" * 30
    cut = find_loop(text)
    assert cut is not None
    assert text[:cut] == "Kopf\nDer Patient wurde entlassen.\n"


def test_find_loop_repeated_block_and_run_on() -> None:
    block = "| Kalium | 5,4 |\n| Natrium | 139 |\n| CRP | 0,5 |\n"
    assert find_loop("Labor\n" + block * 12) is not None
    assert find_loop("Text " + "und so weiter und so fort " * 40) is not None


def test_find_loop_ignores_legitimate_repetition() -> None:
    form = "| Datum | Unterschrift |\n|---|---|\n" + "|  |  |\n" * 25  # empty form rows
    assert find_loop(form) is None
    table = "\n".join(f"| Wert {i} | 5,4 | mmol/l |" for i in range(60))
    assert find_loop(table) is None
    assert find_loop("ja\nja\nja\nnein\nja\nja") is None
    assert find_loop("Normalbefund.\n" * 5) is None


def test_find_loop_thresholds_halve_when_truncated() -> None:
    text = "Der Patient wurde entlassen.\n" * 5
    assert find_loop(text) is None
    assert find_loop(text, truncated=True) is not None
    assert find_loop("|  |  |\n" * 25, truncated=True) is not None


def test_join_tiles_drops_seam_duplicates() -> None:
    a = "Zeile 1\nZeile 2\nZeile 3"
    b = "Zeile 2\nZeile 3\nZeile 4"
    assert join_tiles([a, b]) == "Zeile 1\nZeile 2\nZeile 3\n\nZeile 4"
    assert join_tiles(["A", "B"]) == "A\n\nB"
    assert join_tiles(["nur eins"]) == "nur eins"
