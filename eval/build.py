"""Builders for the corpus documents. Each returns the file bytes and its ground truth.

All raster content is produced by rendering PDFs with pdfium, so the corpus looks the same on
every platform (no dependency on installed fonts, except the optional handwriting font).
"""

from __future__ import annotations

import io
import random
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from PIL import Image, ImageFilter

from eval.content import MED_TITLE, Block, Letter, letter_blocks, to_markdown

A4 = (595.2756, 841.8898)


# ---------- helpers ----------


def render_pdf(pdf: bytes, dpi: int) -> list[Image.Image]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    try:
        return [doc[i].render(scale=dpi / 72).to_pil().convert("RGB") for i in range(len(doc))]
    finally:
        doc.close()


def page_texts(pdf: bytes) -> list[str]:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    try:
        return [" ".join(doc[i].get_textpage().get_text_range().split()) for i in range(len(doc))]
    finally:
        doc.close()


def images_to_pdf(images: list[tuple[Image.Image, str, int]], hidden_text: list[list[str]] | None = None) -> bytes:
    """One full-page image per page. `images`: (image, format, quality). `hidden_text`: invisible lines per page."""
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)
    for number, (image, fmt, quality) in enumerate(images):
        data = io.BytesIO()
        image.save(data, fmt, **({"quality": quality} if fmt == "JPEG" else {}))
        data.seek(0)
        width, height = A4 if image.height >= image.width else (A4[1], A4[0])
        c.setPageSize((width, height))
        c.drawImage(ImageReader(data), 0, 0, width=width, height=height)
        if hidden_text:
            text = c.beginText(50, height - 60)
            text.setTextRenderMode(3)
            text.setFont("Helvetica", 9)
            for line in hidden_text[number]:
                text.textLine(line)
            c.drawText(text)
        c.showPage()
    c.save()
    return buf.getvalue()


def degrade(image: Image.Image, seed: int, skew: float) -> Image.Image:
    """What a tired office scanner does: slight rotation, blur, speckle."""
    rng = random.Random(seed)  # noqa: S311
    out = image.rotate(skew, expand=False, fillcolor="white", resample=Image.Resampling.BICUBIC)
    out = out.filter(ImageFilter.GaussianBlur(0.7))
    noise = Image.frombytes("L", out.size, rng.randbytes(out.width * out.height))
    return Image.blend(out, Image.merge("RGB", (noise, noise, noise)), 0.10)


def bad_ocr(text: str, seed: int) -> str:
    """Typical scanner-OCR damage, for the invisible text layer."""
    rng = random.Random(seed)  # noqa: S311
    swaps = {"rn": "m", "l": "I", ",": ".", "ü": "u", "ä": "a", "ß": "B", "0": "O", "µ": "u", "5": "S"}
    out = text
    for old, new in swaps.items():
        parts = out.split(old)
        out = parts[0] + "".join((new if rng.random() < 0.4 else old) + p for p in parts[1:])
    return out


def plain_lines(blocks: list[Block]) -> list[str]:
    lines: list[str] = []
    for block in blocks:
        if block[0] in ("h",):
            lines.append(block[2])
        elif block[0] == "p":
            lines.append(block[1])
        elif block[0] == "l":
            lines += block[1]
        elif block[0] == "t":
            lines += [" ".join(r) for r in block[1]]
        elif block[0] == "m":
            lines += [block[1], *(" ".join(r) for r in block[2])]
    return lines


# ---------- PDF letter ----------


def pdf_letter(letter: Letter, columns: int = 1) -> tuple[bytes, list[list[Block]]]:
    """A digital PDF with running header/footer. Returns the bytes and the blocks of every page."""
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import (
        BaseDocTemplate,
        Frame,
        KeepTogether,
        PageTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
    )

    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    width, height = A4

    def furniture(c, _doc) -> None:  # type: ignore[no-untyped-def]
        c.setFont("Helvetica", 8)
        c.drawString(40, height - 30, letter.header)
        c.drawString(40, 25, f"{letter.footer} · Seite {c.getPageNumber()}")

    grid = [("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("FONTSIZE", (0, 0), (-1, -1), 8 if columns == 2 else 9)]
    blocks = letter_blocks(letter)
    story: list[object] = []
    for block in blocks:
        kind = block[0]
        if kind == "h":
            story.append(Paragraph(block[2], styles["Heading1" if block[1] == 1 else "Heading2"]))
        elif kind == "p":
            story.append(KeepTogether([Paragraph(block[1], body)]))
        elif kind == "l":
            story += [KeepTogether([Paragraph(f"• {item}", body)]) for item in block[1]]
        elif kind == "t":
            table = Table(block[1], repeatRows=1)
            table.setStyle(TableStyle(grid))
            story += [table, Spacer(1, 10)]
        elif kind == "m":
            table = Table([[block[1]] + [""] * (len(block[2][0]) - 1), *block[2]])
            table.setStyle(TableStyle([*grid, ("SPAN", (0, 0), (-1, 0))]))
            story += [KeepTogether([table]), Spacer(1, 10)]
    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, invariant=1)
    if columns == 2:
        gap = 18
        col = (width - 80 - gap) / 2
        frames = [Frame(40, 50, col, height - 110, id="l"), Frame(40 + col + gap, 50, col, height - 110, id="r")]
    else:
        frames = [Frame(50, 50, width - 100, height - 110, id="one")]
    doc.addPageTemplates([PageTemplate(id="p", frames=frames, onPage=furniture)])
    doc.build(story)
    pdf = buf.getvalue()

    # Where did each block end up? Unique text of the block (or of each table row) is looked up per page.
    texts = page_texts(pdf)

    def page_of(marker: str) -> int:
        key = " ".join(marker.split())[:40]
        hits = [i for i, text in enumerate(texts) if key in text]
        if len(hits) != 1:
            raise RuntimeError(f"corpus generator: marker found on {len(hits)} pages")
        return hits[0]

    pages: list[list[Block]] = [[] for _ in texts]
    for block in blocks:
        kind = block[0]
        if kind == "h":
            pages[page_of(block[2])].append(block)
        elif kind == "p":
            pages[page_of(block[1])].append(block)
        elif kind == "l":
            for item in block[1]:
                target = pages[page_of(item)]
                if target and target[-1][0] == "l":
                    target[-1][1].append(item)
                else:
                    target.append(("l", [item]))
        elif kind == "t":
            # The header row repeats wherever the table continues: on the next page or in the next column.
            header, rows = block[1][0], block[1][1:]
            head = " ".join(header)
            for row in rows:
                key = " ".join(cell for cell in row if cell)  # the whole row: a value alone may occur in the text
                number = page_of(key)
                text = texts[number]
                part = text.count(head, 0, text.index(key[:40]))
                target = pages[number]
                if target and target[-1][0] == "t" and target[-1][1][0] == header and target[-1][3] == part:
                    target[-1][1].append(row)
                else:
                    target.append(("t", [header, row], None, part))
        elif kind == "m":
            pages[page_of(block[2][0][0] + " " + block[2][0][1])].append(block)
    return pdf, pages


def paged_truth(letter: Letter, pages: list[list[Block]], furniture: bool = True) -> list[str]:
    out = []
    for number, blocks in enumerate(pages, start=1):
        full = list(blocks)
        if furniture:
            full = [("p", letter.header), *blocks, ("p", f"{letter.footer} · Seite {number}")]
        out.append(to_markdown(full))
    return out


def scanned_letter(
    letter: Letter, dpi: int, noisy: bool, ocr_layer: bool, seed: int, harsh: bool = False
) -> tuple[bytes, list[list[Block]]]:
    pdf, pages = pdf_letter(letter, columns=1)
    rng = random.Random(seed)  # noqa: S311
    images = []
    for number, image in enumerate(render_pdf(pdf, dpi)):
        if harsh:  # beyond the brief: a bad fax-like copy, to see where reading starts to fail
            worn = degrade(degrade(image, seed + number, 3.0), seed + 50 + number, 0.0)
            images.append((worn.convert("L").convert("RGB"), "JPEG", 25))
        elif noisy:
            skew = rng.choice([-1, 1]) * rng.uniform(1.0, 3.0)
            images.append((degrade(image, seed + number, skew), "JPEG", 55))
        else:
            images.append((image, "JPEG", 90))
    hidden = None
    if ocr_layer:
        hidden = [
            [bad_ocr(line, seed + i)[:110] for line in [letter.header, *plain_lines(blocks), letter.footer]]
            for i, blocks in enumerate(pages)
        ]
    return images_to_pdf(images, hidden), pages


# ---------- small raster pieces ----------


def text_image(lines: list[str], width_pt: float = 0, dpi: int = 200, size: int = 12) -> Image.Image:
    """Lines of text as a tightly cropped "scan". Wide enough for the longest line unless a width is given."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    longest = max(stringWidth(line, "Helvetica-Bold" if i == 0 else "Helvetica", size) for i, line in enumerate(lines))
    if longest + 36 > width_pt:
        if width_pt:
            raise RuntimeError("corpus generator: text does not fit the image")
        width_pt = longest + 36
    height_pt = 30 + len(lines) * (size * 1.6)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(width_pt, height_pt), invariant=1)
    for i, line in enumerate(lines):
        c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", size)
        c.drawString(18, height_pt - 28 - i * size * 1.6, line)
    c.showPage()
    c.save()
    return render_pdf(buf.getvalue(), dpi)[0]


def photo_of(page: Image.Image, seed: int) -> Image.Image:
    """A phone photo of a printed page: on a desk, seen at an angle, with a shadow across it."""
    rng = random.Random(seed)  # noqa: S311
    w, h = page.size
    canvas_size = (int(w * 1.25), int(h * 1.2))
    desk = Image.new("RGB", canvas_size, (92, 70, 52))
    ox, oy = int(w * 0.12), int(h * 0.1)
    # Corners of the page on the desk: top edge shorter than the bottom edge.
    inset = int(w * rng.uniform(0.04, 0.08))
    quad = [(ox + inset, oy), (ox + w - inset, oy + int(h * 0.01)), (ox + w, oy + h), (ox, oy + h - int(h * 0.01))]
    coeffs = _perspective(quad, [(0, 0), (w, 0), (w, h), (0, h)])
    warped = page.transform(
        canvas_size, Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC, fillcolor=(0, 0, 0)
    )
    mask = Image.new("L", page.size, 255).transform(
        canvas_size, Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BICUBIC
    )
    desk.paste(warped, (0, 0), mask)
    shadow = Image.linear_gradient("L").resize(canvas_size).rotate(rng.uniform(20, 60))
    shadow = shadow.point(lambda v: 150 + v * 105 // 255)
    out = Image.composite(desk, Image.new("RGB", canvas_size, "black"), shadow)
    return out.filter(ImageFilter.GaussianBlur(0.6))


def _perspective(target: list[tuple[int, int]], source: list[tuple[int, int]]) -> list[float]:
    """Coefficients for PIL's perspective transform mapping `source` corners onto `target`."""
    rows = []
    for (x, y), (u, v) in zip(target, source, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, v])
    # Gaussian elimination on the 8x9 system.
    n = 8
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(rows[r][i]))
        rows[i], rows[pivot] = rows[pivot], rows[i]
        for r in range(n):
            if r != i:
                factor = rows[r][i] / rows[i][i]
                rows[r] = [a - factor * b for a, b in zip(rows[r], rows[i], strict=True)]
    return [rows[i][8] / rows[i][i] for i in range(n)]


# ---------- Office ----------


def docx_letter(letter: Letter, scan: bool = True) -> tuple[bytes, str]:
    import docx

    d = docx.Document()
    section = d.sections[0]
    section.header.paragraphs[0].text = letter.header
    section.footer.paragraphs[0].text = letter.footer
    blocks = letter_blocks(letter, scan=scan)
    for block in blocks:
        kind = block[0]
        if kind == "h":
            d.add_heading(block[2], level=block[1])
        elif kind == "p":
            if scan and block[1] == letter.scan_lines[0]:
                d.add_picture(_png(text_image(letter.scan_lines)), width=docx.shared.Inches(5.5))
            elif not (scan and block[1] in letter.scan_lines):
                d.add_paragraph(block[1])
        elif kind == "l":
            for item in block[1]:
                d.add_paragraph(item, style="List Bullet")
        elif kind in ("t", "m"):
            rows = block[1] if kind == "t" else [[block[1]] + [""] * (len(block[2][0]) - 1), *block[2]]
            table = d.add_table(rows=len(rows), cols=len(rows[0]))
            table.style = "Table Grid"
            for r, row in enumerate(rows):
                for c, value in enumerate(row):
                    table.cell(r, c).text = value
            if kind == "m":
                table.cell(0, 0).merge(table.cell(0, len(rows[0]) - 1)).text = block[1]
            d.add_paragraph("")
    buf = io.BytesIO()
    d.save(buf)
    truth = to_markdown([("p", letter.header), *blocks, ("p", letter.footer)])
    return buf.getvalue(), truth


def _png(image: Image.Image) -> io.BytesIO:
    buf = io.BytesIO()
    image.save(buf, "PNG")
    buf.seek(0)
    return buf


def xlsx_book(letter: Letter) -> tuple[bytes, str]:
    """Two sheets: lab values with numeric cells and formulas (with cached results), and a merged title."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Labor"
    ws.append(["Parameter", "Wert", "Einheit", "Referenz"])
    numbers = []
    rows = []
    for name, value, unit, ref in letter.lab[1:]:
        try:
            number: float | str = float(value.replace(",", "."))
            numbers.append(number)
        except ValueError:
            number = value
        ws.append([name, number, unit, ref])
        rows.append([name, _excel(number), unit, ref])
    last = len(rows) + 1
    total = round(sum(numbers), 2)
    count = len(numbers)
    ws.append(["Summe der Werte", f"=SUM(B2:B{last})", "", ""])
    ws.append(["Anzahl Zahlenwerte", f"=COUNT(B2:B{last})", "", ""])
    ws2 = wb.create_sheet("Medikation")
    ws2.append([MED_TITLE, None, None])
    ws2.merge_cells("A1:C1")
    for med in letter.meds:
        ws2.append(med)
    buf = io.BytesIO()
    wb.save(buf)
    data = _cache_formulas(buf.getvalue(), {f"B{last + 1}": total, f"B{last + 2}": count})
    truth = "\n\n".join(
        [
            "## Blatt: Labor",
            to_markdown(
                [
                    (
                        "t",
                        [
                            ["Parameter", "Wert", "Einheit", "Referenz"],
                            *rows,
                            ["Summe der Werte", _excel(total), "", ""],
                            ["Anzahl Zahlenwerte", _excel(count), "", ""],
                        ],
                    )
                ]
            ),
            "## Blatt: Medikation",
            to_markdown([("m", MED_TITLE, letter.meds)]),
        ]
    )
    return data, truth


def _excel(value: float | str) -> str:
    """How a number is stored in the file (not how a German Excel would display it)."""
    if isinstance(value, str):
        return value
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _cache_formulas(xlsx: bytes, results: dict[str, float]) -> bytes:
    """openpyxl writes formulas without results; Excel would store them. Add them by hand."""
    src = zipfile.ZipFile(io.BytesIO(xlsx))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            content = src.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                text = content.decode("utf-8")
                for cell, value in results.items():
                    pattern = re.compile(rf'(<c r="{cell}"[^>]*>\s*<f>[^<]*</f>)\s*(?:<v\s*/>|<v></v>)?')
                    text, hits = pattern.subn(lambda m, v=value: f"{m.group(1)}<v>{_excel(v)}</v>", text)
                    if hits != 1:
                        raise RuntimeError("corpus generator: formula cell not found")
                content = text.encode("utf-8")
            dst.writestr(item, content)
    return out.getvalue()


def pptx_deck(letter: Letter) -> tuple[bytes, list[str]]:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = f"Fallvorstellung {letter.ward}"
    frame = s1.placeholders[1].text_frame
    frame.text = letter.diagnoses[0]
    for item in letter.diagnoses[1:]:
        frame.add_paragraph().text = item
    note1 = f"Sprechernotiz: {letter.patient}, geb. {letter.born}, Aufnahme am {letter.stay[0]}."
    s1.notes_slide.notes_text_frame.text = note1
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Laborwerte bei Aufnahme"
    lab = letter.lab[:7]
    table = s2.shapes.add_table(len(lab), 4, Inches(0.5), Inches(1.5), Inches(9), Inches(3.5)).table
    for r, row in enumerate(lab):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    note2 = "Sprechernotiz: Kalium und Kreatinin im Verlauf zeigen."
    s2.notes_slide.notes_text_frame.text = note2
    buf = io.BytesIO()
    prs.save(buf)
    truth = [
        to_markdown([("h", 1, f"Fallvorstellung {letter.ward}"), ("l", letter.diagnoses), ("p", note1)]),
        to_markdown([("h", 1, "Laborwerte bei Aufnahme"), ("t", lab), ("p", note2)]),
    ]
    return buf.getvalue(), truth


# ---------- form ----------

_HANDWRITING = [
    "/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
]


def form_scan(letter: Letter, seed: int) -> tuple[bytes, str]:
    """A filled admission form: typed field values, check boxes, a stamp and handwritten initials."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    hand = "Helvetica-Oblique"
    for path in _HANDWRITING:
        if Path(path).is_file():
            try:
                pdfmetrics.registerFont(TTFont("Hand", path))
                hand = "Hand"
                break
            except Exception:  # noqa: S112 - try the next candidate
                continue
    height = A4[1]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(60, height - 80, "Aufnahmebogen")
    fields = [
        ("Name, Vorname", letter.patient),
        ("Geburtsdatum", letter.born),
        ("Aufnahmedatum", letter.stay[0]),
        ("Station", letter.ward),
        ("Kalium bei Aufnahme", f"{letter.values.get('Kalium', '5,4')} mmol/l"),
    ]
    y = height - 130
    for label, value in fields:
        c.setFont("Helvetica", 11)
        c.drawString(60, y, f"{label}:")
        c.setFont("Courier", 11)
        c.drawString(230, y, value)
        c.line(225, y - 3, 520, y - 3)
        y -= 34
    boxes = [("Nüchtern", True), ("Allergien bekannt", False), ("Antikoagulation", True), ("Schrittmacher", False)]
    for label, checked in boxes:
        c.setFont("Helvetica", 11)
        c.rect(60, y - 2, 12, 12)
        if checked:
            c.setLineWidth(1.6)
            c.line(61, y - 1, 71, y + 9)
            c.line(61, y + 9, 71, y - 1)
            c.setLineWidth(1)
        c.drawString(82, y, label)
        y -= 26
    stamp = f"Klinik Musterstadt · Eingang {letter.stay[0]}"
    c.saveState()
    c.translate(300, y - 130)
    c.rotate(8)
    c.setStrokeColorRGB(0.75, 0.1, 0.1)
    c.setFillColorRGB(0.75, 0.1, 0.1)
    c.setLineWidth(2)
    c.roundRect(0, 0, 220, 38, 6)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(10, 15, stamp)
    c.restoreState()
    initials = "".join(
        part[0] + ". " for part in letter.doctor.replace("Dr. ", "").replace("Prof. ", "").replace("med. ", "").split()
    ).strip()
    c.setFont("Helvetica", 11)
    c.drawString(60, y - 30, "Kürzel Aufnahme:")
    c.setFillColorRGB(0.1, 0.1, 0.5)
    c.setFont(hand, 20)
    c.drawString(175, y - 33, initials)
    c.showPage()
    c.save()
    page = render_pdf(buf.getvalue(), 200)[0]
    scan = degrade(page, seed, 0.8)
    truth = "\n\n".join(
        [
            "# Aufnahmebogen",
            *[f"{label}: {value}" for label, value in fields],
            *[f"{'☒' if checked else '☐'} {label}" for label, checked in boxes],
            f"Kürzel Aufnahme: [handschriftlich: {initials}]",
            f"[Stempel: {stamp}]",
        ]
    )
    return images_to_pdf([(scan, "JPEG", 75)]), truth


# ---------- mixed PDF, e-mail, broken files ----------


def mixed_pdf(letter: Letter) -> tuple[bytes, list[str], list[str]]:
    """Page 1 digital, page 2 a full-page scan, page 3 digital with a pasted screenshot."""
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Paragraph

    style = getSampleStyleSheet()["BodyText"]
    width, height = A4
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)

    def paragraphs(texts: list[str], top: float) -> float:
        for text in texts:
            p = Paragraph(text, style)
            _w, h = p.wrap(width - 120, height)
            p.drawOn(c, 60, top - h)
            top -= h + 10
        return top

    page1 = [letter.paragraphs[0], letter.paragraphs[1]]
    paragraphs(page1, height - 70)
    c.showPage()
    scan_page = [letter.scan_lines[0], *letter.scan_lines[1:]]
    c.drawImage(ImageReader(_png(_full_page(scan_page))), 0, 0, width=width, height=height)
    c.showPage()
    above = "Screenshot aus dem Laborsystem (eingefügt):"
    below = letter.paragraphs[3]
    shot_lines = ["Laborsystem – Verlauf", *[f"{r[0]}: {r[1]} {r[2]}".strip() for r in letter.lab[1:5]]]
    top = paragraphs([above], height - 70)
    shot = text_image(shot_lines, width_pt=360, dpi=150)
    shot_h = 360 * shot.height / shot.width
    c.drawImage(ImageReader(_png(shot)), 60, top - shot_h, width=360, height=shot_h)
    paragraphs([below], top - shot_h - 14)
    c.showPage()
    c.save()
    truth = [
        "\n\n".join(page1),
        "\n\n".join(["# " + scan_page[0], *scan_page[1:]]),
        "\n\n".join([above, *shot_lines, below]),
    ]
    return buf.getvalue(), truth, ["digital", "scanned", "mixed"]


def _full_page(lines: list[str]) -> Image.Image:
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)
    for i, line in enumerate(lines):
        c.setFont("Helvetica-Bold" if i == 0 else "Helvetica", 16 if i == 0 else 12)
        c.drawString(70, A4[1] - 100 - i * 28, line)
    c.showPage()
    c.save()
    return degrade(render_pdf(buf.getvalue(), 200)[0], 5, 0.6)


def eml(letter: Letter, attachments: list[tuple[str, bytes, str]]) -> tuple[bytes, str]:
    from email.message import EmailMessage

    msg = EmailMessage()
    sender = f"{letter.doctor} <station@uk-musterstadt.example>"
    recipient = "Praxis Dr. Beispiel <praxis@hausarzt.example>"
    date = "Mon, 06 Apr 2026 09:15:00 +0200"
    subject = f"Entlassbrief {letter.patient}, geb. {letter.born}"
    msg["From"], msg["To"], msg["Date"], msg["Subject"] = sender, recipient, date, subject
    body = (
        "Sehr geehrte Damen und Herren,\n\n"
        f"anbei erhalten Sie den Entlassbrief zu {letter.patient}. Das Kalium lag zuletzt bei "
        f"{letter.values.get('Kalium', '4,6')} mmol/l; wir bitten um Kontrolle in 7 Tagen.\n\n"
        f"Mit freundlichen Grüßen\n{letter.doctor}"
    )
    msg.set_content(body)
    for name, data, mime in attachments:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    # As stored in the file: the mail library quotes display names that contain dots.
    header = f"**Von:** {msg['From']}\n**An:** {msg['To']}\n**Datum:** {date}\n**Betreff:** {subject}"
    return msg.as_bytes(), header + "\n\n" + body


def encrypted_pdf() -> bytes:
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, encrypt=StandardEncryption("geheim", ownerPassword="owner", canPrint=0))
    c.drawString(60, 700, "Dieser Text darf nie in einer Antwort erscheinen.")
    c.save()
    return buf.getvalue()


def pixel_bomb() -> bytes:
    """A PNG that claims 60000 x 60000 pixels in a few kilobytes."""
    import struct
    import zlib

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))

    header = struct.pack(">IIBBBBB", 60000, 60000, 1, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"\x00" * 1000))
        + chunk(b"IEND", b"")
    )


# ---------- LibreOffice (legacy formats) ----------


def soffice() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def convert_with_libreoffice(data: bytes, source_ext: str, target: str) -> bytes:
    """Produce a legacy file from a modern one. Only used by the generator, never by the service."""
    binary = soffice()
    if binary is None:
        raise RuntimeError("LibreOffice not installed")
    with tempfile.TemporaryDirectory(prefix="katdoc_eval_") as tmp:
        src = Path(tmp) / f"in.{source_ext}"
        src.write_bytes(data)
        profile = Path(tmp) / "profile"
        subprocess.run(
            [
                binary,
                f"-env:UserInstallation=file://{profile}",
                "--headless",
                "--convert-to",
                target,
                "--outdir",
                tmp,
                str(src),
            ],
            check=True,
            capture_output=True,
            timeout=180,
        )
        return (Path(tmp) / f"in.{target.split(':')[0]}").read_bytes()


# ---------- benchmark documents ----------


def merge_pdfs(parts: list[bytes]) -> bytes:
    import pypdfium2 as pdfium

    out = pdfium.PdfDocument.new()
    sources = [pdfium.PdfDocument(part) for part in parts]
    try:
        for source in sources:
            out.import_pages(source)
        buf = io.BytesIO()
        out.save(buf)
        return buf.getvalue()
    finally:
        out.close()
        for source in sources:
            source.close()


def bench_pdf(pages: int) -> bytes:
    """A digital PDF with exactly `pages` pages of letter content."""
    import pypdfium2 as pdfium

    from eval.content import make_letter

    parts, count, seed = [], 0, 100
    while count < pages:
        pdf, layout = pdf_letter(make_letter(seed, lab_rows=28), columns=1)
        parts.append(pdf)
        count += len(layout)
        seed += 1
    merged = pdfium.PdfDocument(merge_pdfs(parts))
    try:
        for index in range(len(merged) - 1, pages - 1, -1):
            merged.del_page(index)
        buf = io.BytesIO()
        merged.save(buf)
        return buf.getvalue()
    finally:
        merged.close()


def bench_scan(pages: int, dpi: int = 200) -> bytes:
    images = [(degrade(image, 500 + i, 1.5), "JPEG", 70) for i, image in enumerate(render_pdf(bench_pdf(pages), dpi))]
    return images_to_pdf(images)


def bench_docx(letters: int = 5) -> bytes:
    """Roughly one page per letter."""
    import docx

    from eval.content import make_letter

    d = docx.Document()
    for number in range(letters):
        letter = make_letter(200 + number)
        for block in letter_blocks(letter):
            if block[0] == "h":
                d.add_heading(block[2], level=block[1])
            elif block[0] == "p":
                d.add_paragraph(block[1])
            elif block[0] == "l":
                for item in block[1]:
                    d.add_paragraph(item, style="List Bullet")
            else:
                rows = block[1] if block[0] == "t" else block[2]
                table = d.add_table(rows=len(rows), cols=len(rows[0]))
                for r, row in enumerate(rows):
                    for c, value in enumerate(row):
                        table.cell(r, c).text = value
        if number < letters - 1:
            d.add_page_break()
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()
