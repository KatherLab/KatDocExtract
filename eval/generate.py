"""Build the synthetic corpus.

    uv run python -m eval.generate            # writes eval/corpus/

Documents are regenerated from code (not committed); the ground truth and the manifest are
committed so that changes to them are visible in review.
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

from eval import build
from eval.content import letter_blocks, make_letter, to_markdown

CORPUS = Path(__file__).parent / "corpus"


class Corpus:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.items: list[dict[str, object]] = []
        root.mkdir(parents=True, exist_ok=True)

    def add(self, name: str, data: bytes, category: str, truth: str | list[str] | None = None, **meta: object) -> None:
        (self.root / name).write_bytes(data)
        item: dict[str, object] = {"id": name, "category": category, "expected_status": 200, **meta}
        if truth is not None:
            text = truth if isinstance(truth, str) else "\n\n".join(truth)
            (self.root / f"{name}.gt.md").write_text(text + "\n", encoding="utf-8")
            item["pages"] = 1 if isinstance(truth, str) else len(truth)
        self.items.append(item)

    def save(self) -> None:
        (self.root / "manifest.json").write_text(
            json.dumps(self.items, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )


def generate(root: Path = CORPUS) -> list[dict[str, object]]:
    corpus = Corpus(root)
    one = make_letter(1, lab_rows=8)
    two = make_letter(2, lab_rows=28)  # long lab table: breaks across pages

    # --- Office and digital PDF: text structure, no vision model (except the embedded scan) ---
    docx_scan, truth = build.docx_letter(one, scan=True)
    corpus.add("brief_mit_scan.docx", docx_scan, "digital", truth, vlm="embedded")
    docx_plain, truth_plain = build.docx_letter(two, scan=False)
    corpus.add("brief.docx", docx_plain, "digital", truth_plain, vlm="none")
    corpus.add("falsche_endung.pdf", docx_plain, "digital", truth_plain, vlm="none", note="DOCX mit Endung .pdf")

    pdf_one, pages_one = build.pdf_letter(one, columns=1)
    truth_one = build.paged_truth(one, pages_one)
    corpus.add("brief.pdf", pdf_one, "digital", truth_one, vlm="none", kinds=["digital"] * len(pages_one))
    pdf_two, pages_two = build.pdf_letter(two, columns=2)
    corpus.add(
        "brief_zweispaltig.pdf", pdf_two, "digital", build.paged_truth(two, pages_two), vlm="none",
        kinds=["digital"] * len(pages_two),
    )  # fmt: skip
    pdf_long, pages_long = build.pdf_letter(two, columns=1)
    truth_long = build.paged_truth(two, pages_long)
    corpus.add(
        "brief_lange_tabelle.pdf", pdf_long, "digital", truth_long, vlm="none", kinds=["digital"] * len(pages_long)
    )

    xlsx, truth = build.xlsx_book(one)
    corpus.add("tabellen.xlsx", xlsx, "digital", truth, vlm="none")
    pptx, slides = build.pptx_deck(one)
    corpus.add("folien.pptx", pptx, "digital", slides, vlm="none")

    mail, mail_truth = build.eml(
        one, [("Entlassbrief.pdf", pdf_one, "application/pdf"), ("Brief.docx", docx_plain, "application/octet-stream")]
    )
    corpus.add(
        "mail.eml", mail, "digital",
        "\n\n".join([mail_truth, "## Anhang: Entlassbrief.pdf", *truth_one, "## Anhang: Brief.docx", truth_plain]),
        vlm="none",
    )  # fmt: skip

    if build.soffice():
        for target, ext, source, source_ext, gt in (
            ("doc", "doc", docx_plain, "docx", truth_plain),
            ("rtf", "rtf", docx_plain, "docx", truth_plain),
            ("odt", "odt", docx_plain, "docx", truth_plain),
            ("xls", "xls", xlsx, "xlsx", truth),
            ("ppt", "ppt", pptx, "pptx", slides),
        ):
            data = build.convert_with_libreoffice(source, source_ext, target)
            corpus.add(
                f"legacy.{ext}",
                data,
                "digital",
                gt if ext != "xls" else build.xlsx_book(one)[1],
                vlm="none",
                legacy=True,
            )
    else:
        print("LibreOffice not found: legacy formats (DOC, RTF, ODT, XLS, PPT) are left out of the corpus.")

    # --- Scans: every page is read by the vision model ---
    scan, pages = build.scanned_letter(one, dpi=300, noisy=False, ocr_layer=False, seed=11)
    corpus.add(
        "scan_300dpi_sauber.pdf",
        scan,
        "scan_clean",
        build.paged_truth(one, pages),
        vlm="pages",
        kinds=["scanned"] * len(pages),
    )
    scan, pages = build.scanned_letter(two, dpi=300, noisy=False, ocr_layer=False, seed=12)
    corpus.add(
        "scan_300dpi_sauber_lang.pdf",
        scan,
        "scan_clean",
        build.paged_truth(two, pages),
        vlm="pages",
        kinds=["scanned"] * len(pages),
    )
    scan, pages = build.scanned_letter(one, dpi=200, noisy=True, ocr_layer=False, seed=13)
    corpus.add(
        "scan_200dpi_verrauscht.pdf",
        scan,
        "scan_noisy",
        build.paged_truth(one, pages),
        vlm="pages",
        kinds=["scanned"] * len(pages),
    )
    scan, pages = build.scanned_letter(two, dpi=200, noisy=True, ocr_layer=False, seed=14)
    corpus.add(
        "scan_200dpi_verrauscht_lang.pdf",
        scan,
        "scan_noisy",
        build.paged_truth(two, pages),
        vlm="pages",
        kinds=["scanned"] * len(pages),
    )
    scan, pages = build.scanned_letter(one, dpi=200, noisy=True, ocr_layer=True, seed=15)
    corpus.add(
        "scan_200dpi_verrauscht_ocr_ebene.pdf", scan, "scan_noisy", build.paged_truth(one, pages), vlm="pages",
        kinds=["scanned_with_ocr_layer"] * len(pages),
    )  # fmt: skip

    # --- Special cases: reported, no acceptance threshold in the brief ---
    scan, pages = build.scanned_letter(two, dpi=120, noisy=True, ocr_layer=False, seed=16, harsh=True)
    corpus.add(
        "scan_120dpi_sehr_schlecht.pdf", scan, "special", build.paged_truth(two, pages), vlm="pages",
        kinds=["scanned"] * len(pages), note="härter als im Auftrag verlangt",
    )  # fmt: skip
    form, truth = build.form_scan(one, seed=21)
    corpus.add("formular_scan.pdf", form, "special", truth, vlm="pages", kinds=["scanned"])
    mixed, truths, kinds = build.mixed_pdf(one)
    corpus.add("gemischt.pdf", mixed, "special", truths, vlm="pages", kinds=kinds)

    page_images = build.render_pdf(pdf_one, 200)
    first = build.paged_truth(one, pages_one)[0]
    photo = io.BytesIO()
    build.photo_of(page_images[0], seed=31).save(photo, "JPEG", quality=85)
    corpus.add("foto.jpg", photo.getvalue(), "special", first, vlm="pages")
    heic = io.BytesIO()
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        page_images[0].save(heic, "HEIF", quality=80)
        corpus.add("seite.heic", heic.getvalue(), "special", first, vlm="pages")
    except Exception as exc:
        print(f"HEIC left out: {type(exc).__name__}")
    tiff = io.BytesIO()
    tiff_pages = build.render_pdf(pdf_long, 200)
    tiff_pages[0].save(
        tiff, "TIFF", save_all=True, append_images=tiff_pages[1:], compression="tiff_lzw", dpi=(200, 200)
    )
    corpus.add("mehrseitig.tiff", tiff.getvalue(), "special", truth_long, vlm="pages")

    # --- Broken input: the right status code, and never any content in the error ---
    corpus.add("verschluesselt.pdf", build.encrypted_pdf(), "broken", expected_status=422)
    corpus.add("beschaedigt.pdf", pdf_one[: len(pdf_one) // 3], "broken", expected_status=422)
    corpus.add("leer.pdf", b"", "broken", expected_status=422)
    corpus.add("pixelbombe.png", build.pixel_bomb(), "broken", expected_status=413)
    corpus.add("unbekannt.bin", bytes(range(256)) * 8, "broken", expected_status=415)

    corpus.save()
    return corpus.items


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=CORPUS)
    args = parser.parse_args()
    items = generate(args.out)
    print(f"{len(items)} documents in {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = ["CORPUS", "generate", "letter_blocks", "to_markdown"]
