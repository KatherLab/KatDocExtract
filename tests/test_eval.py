"""The eval tooling: metrics must be strict where it matters, and external documents must stay private."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from eval import build
from eval.content import letter_blocks, make_letter, to_markdown
from eval.metrics import blocks, normalize, numbers, score, tables
from eval.run import Result, aggregate, load_extra, percentile, report

TABLE = "| Parameter | Wert | Einheit |\n|---|---|---|\n| Kalium | 5,4 | mmol/l |\n| CRP | < 0,5 | mg/dl |"


def test_normalisation_ignores_markdown_but_not_characters() -> None:
    assert normalize("# Titel\n\n- **Punkt** eins\n\n| a | b |\n|---|---|\n| c | d |") == "Titel Punkt eins a b c d"
    assert normalize("<table><tr><td>a</td><td>b &amp; c</td></tr></table>") == "a b & c"
    assert normalize("• Punkt") == "Punkt"
    assert normalize("Wert   5,4\n\n\nmmol/l") == "Wert 5,4 mmol/l"
    assert normalize("5-4") != normalize("5–4")  # dash kinds are content


def test_identical_text_in_different_table_syntax_scores_perfect() -> None:
    html = (
        "<table><tr><td>Parameter</td><td>Wert</td><td>Einheit</td></tr><tr><td>Kalium</td><td>5,4</td><td>mmol/l</td></tr>"
        "<tr><td>CRP</td><td>&lt; 0,5</td><td>mg/dl</td></tr></table>"
    )
    s = score(html, TABLE)
    assert s.cer == 0 and s.wer == 0 and s.number_fidelity == 1 and s.table_f1 == 1 and s.hallucination == 0


def test_number_tokens_carry_unit_and_comparator() -> None:
    found = numbers(
        normalize("Kalium 5,4 mmol/l, CRP < 0,5 mg/dl, RR 153/73 mmHg, am 04.04.2026, 37,9 °C, 1-0-1, ≥ 2 Tage")
    )
    assert set(found) == {"5,4 mmol/l", "<0,5 mg/dl", "153/73 mmHg", "04.04.2026", "37,9 °C", "1-0-1", "≥2 Tage"}


@pytest.mark.parametrize(
    "wrong",
    [
        TABLE.replace("5,4", "5.4"),  # decimal sign
        TABLE.replace("5,4", "54"),  # lost comma
        TABLE.replace("mmol/l", "µmol/l"),  # unit
        TABLE.replace("< 0,5", "0,5"),  # lost comparator
        TABLE.replace("< 0,5", "> 0,5"),
    ],
)
def test_number_fidelity_catches_clinically_relevant_changes(wrong: str) -> None:
    s = score(wrong, TABLE)
    assert s.number_fidelity == 0.5 and s.numbers_missing == 1 and s.numbers_extra == 1
    assert s.cer > 0


def test_table_f1_sees_values_in_the_wrong_column_or_row() -> None:
    shifted = "| Parameter | Wert | Einheit |\n|---|---|---|\n| Kalium | mmol/l | 5,4 |\n| CRP | < 0,5 | mg/dl |"
    assert score(shifted, TABLE).table_f1 < 1
    swapped = "| Parameter | Wert | Einheit |\n|---|---|---|\n| Kalium | < 0,5 | mmol/l |\n| CRP | 5,4 | mg/dl |"
    s = score(swapped, TABLE)
    assert s.table_f1 < 1 and s.number_fidelity < 1  # the unit belongs to the number
    assert score("Kalium 5,4 mmol/l CRP < 0,5 mg/dl", TABLE).table_f1 == 0  # table lost entirely
    assert score("Text", "Nur Text").table_f1 is None


def test_colspan_keeps_columns_aligned() -> None:
    merged = '<table><tr><td colspan="2">Titel</td><td>x</td></tr><tr><td>a</td><td>b</td><td>c</td></tr></table>'
    assert tables(merged) == [[["Titel", "", "x"], ["a", "b", "c"]]]


def test_reading_order_and_hallucination() -> None:
    truth = "Erster Absatz mit etwas Text.\n\nZweiter Absatz mit anderem Text.\n\nDritter Absatz ganz am Schluss."
    assert score(truth, truth).reading_order == 1
    parts = truth.split("\n\n")
    assert score("\n\n".join([parts[1], parts[0], parts[2]]), truth).reading_order == pytest.approx(2 / 3)
    assert score(parts[0], truth).reading_order == pytest.approx(1 / 3)
    invented = score(truth + "\n\nDiagnose: Pneumonie beidseits.", truth)
    assert invented.hallucination == pytest.approx(3 / 18)
    assert score(truth, truth).hallucination == 0
    assert len(blocks(truth)) == 3


def test_ground_truth_of_the_letter_round_trips() -> None:
    letter = make_letter(1)
    truth = to_markdown(letter_blocks(letter, scan=True))
    s = score(truth, truth)
    assert s.cer == 0 and s.numbers_total > 40 and s.table_f1 == 1
    assert make_letter(1) == letter and make_letter(2) != letter  # seeded


def test_generated_pdf_truth_matches_its_own_text_layer() -> None:
    letter = make_letter(2, lab_rows=28)
    for columns in (1, 2):
        pdf, pages = build.pdf_letter(letter, columns=columns)
        texts = build.page_texts(pdf)
        assert len(pages) == len(texts)
        for text, truth in zip(texts, build.paged_truth(letter, pages), strict=True):
            # Same characters on the page and in the ground truth, whatever the order.
            assert sorted(normalize(truth).replace(" ", "")) == sorted(text.replace("•", "").replace(" ", ""))


def test_generator_is_deterministic() -> None:
    letter = make_letter(1)
    assert build.pdf_letter(letter)[0] == build.pdf_letter(letter)[0]
    assert build.scanned_letter(letter, 200, True, True, 3)[0] == build.scanned_letter(letter, 200, True, True, 3)[0]


def test_percentile_and_aggregate() -> None:
    assert percentile([1, 2, 3, 4, 100], 0.5) == 3 and percentile([1, 2, 3, 4, 100], 0.95) == 100
    good = score(TABLE, TABLE).as_dict()
    bad = score(TABLE.replace("5,4", "5.4"), TABLE).as_dict()
    results = [
        Result("a.pdf", "digital", 200, 200, [1.0], 0, 1, ["docling"], [], good),
        Result("b.pdf", "digital", 200, 200, [3.0], 0, 1, ["docling"], [], bad, ["Zahlentreue"]),
    ]
    summary = aggregate(results)["digital"]
    assert summary["number_fidelity"] == 0.75 and summary["passed"] is False and summary["failing"] == ["b.pdf"]
    assert aggregate(results[:1])["digital"]["passed"] is True
    text = report("t", {"x": 1}, results, [])
    assert "**nicht bestanden**" in text and "b.pdf" in text


def test_external_documents_leave_no_names_or_content(tmp_path: Path) -> None:
    secret_name, secret_text = "Mustermann_Max_1970-01-01", "Diagnose: streng vertraulich"
    (tmp_path / f"{secret_name}.txt").write_text(secret_text, encoding="utf-8")
    (tmp_path / f"{secret_name}.txt.gt.md").write_text(secret_text, encoding="utf-8")
    docs = load_extra(tmp_path)
    assert [(d.id, d.name, d.private, d.category) for d in docs] == [("extra-001", "document.txt", True, "extra")]
    assert docs[0].truth == secret_text

    result = Result(
        docs[0].id,
        "extra",
        200,
        200,
        [0.1],
        0,
        1,
        ["passthrough"],
        [],
        score("Diagnose: vertraulich", secret_text).as_dict(),
    )
    artefacts = report("t", {}, [result], []) + json.dumps(
        {"documents": [vars(result)], "summary": aggregate([result])}
    )
    assert "Mustermann" not in artefacts and "vertraulich" not in artefacts and "extra-001" in artefacts


def test_embedded_picture_size_rule() -> None:
    from katdocextract.pipeline.office import may_hold_text

    assert may_hold_text((300, 300), 300) and may_hold_text((750, 262), 300)  # a strip of table rows counts
    assert not may_hold_text((400, 100), 300) and not may_hold_text((150, 150), 300)  # logos
    assert not may_hold_text((3000, 40), 300)  # a rule


def test_committed_ground_truth_matches_the_generator(tmp_path: Path) -> None:
    """Whoever changes the generator must regenerate (and review) the ground truth."""
    from eval.generate import CORPUS, generate

    items = {str(item["id"]): item for item in generate(tmp_path)}
    committed = {item["id"]: item for item in json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))}
    optional = {name for name, item in committed.items() if item.get("legacy")} | {"seite.heic"}
    assert set(committed) - optional <= set(items) <= set(committed)
    for name in items:
        assert items[name] == committed[name]
        truth = tmp_path / f"{name}.gt.md"
        if truth.is_file():
            assert truth.read_text(encoding="utf-8") == (CORPUS / f"{name}.gt.md").read_text(encoding="utf-8"), name
    # Broken documents are broken in the intended way, and nothing here is a real document type by accident.
    assert (tmp_path / "leer.pdf").read_bytes() == b""
    assert (tmp_path / "falsche_endung.pdf").read_bytes()[:2] == b"PK"
