"""Synthetic office fixtures, generated in memory. No real patient data anywhere."""

from __future__ import annotations

import io

LAB = [
    ("Parameter", "Wert", "Einheit", "Referenz"),
    ("Hämoglobin", "13,4", "g/dl", "12,0 – 16,0"),
    ("Kalium", "5,4", "mmol/l", "3,5 – 5,1"),
    ("CRP", "< 0,5", "mg/dl", "≤ 0,5"),
    ("Kreatinin", "88", "µmol/l", "45 – 84"),
    ("Temperatur", "38,2", "°C", "36,5 ± 0,5"),
]
BODY = (
    "Sehr geehrte Frau Kollegin, wir berichten über Herrn Max_Mustermann, geb. 01.02.1960. "
    "Größe 1,82 m, Gewicht 84,5 kg, RR 135/85 mmHg, Übelkeit ≥ 3 Tage, pH < 7,35 & pCO2 > 45."
)


def png(width: int, height: int) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (width, height), "white")
    font = ImageFont.load_default(max(12, height // 12))
    ImageDraw.Draw(img).text((10, 10), "SCAN Befund", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def docx() -> bytes:
    import docx as pydocx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.shared import Inches

    d = pydocx.Document()
    sec = d.sections[0]
    sec.header.paragraphs[0].text = "KOPFZEILE Universitätsklinikum Musterstadt"
    sec.footer.paragraphs[0].text = "FUSSZEILE Tel. 0123 456-789"
    d.add_heading("Arztbrief", level=1)
    d.add_paragraph(BODY)
    d.add_heading("Diagnosen", level=2)
    for item in ["Hyperkaliämie (5,4 mmol/l)", "Arterielle Hypertonie"]:
        d.add_paragraph(item, style="List Bullet")
    t = d.add_table(rows=len(LAB), cols=4)
    for r, row in enumerate(LAB):
        for c, val in enumerate(row):
            t.cell(r, c).text = val
    d.add_paragraph("Medikation bei Entlassung:")
    t2 = d.add_table(rows=2, cols=3)
    t2.cell(0, 0).merge(t2.cell(0, 2)).text = "VERBUNDEN Medikation"
    for c, val in enumerate(("Ramipril", "5 mg", "1-0-0")):
        t2.cell(1, c).text = val
    p = d.add_paragraph("Änderungstest: ")
    w = nsdecls("w")
    p._p.append(parse_xml(f'<w:ins {w} w:id="1" w:author="A"><w:r><w:t>EINGEFUEGT</w:t></w:r></w:ins>'))
    p._p.append(parse_xml(f'<w:del {w} w:id="2" w:author="A"><w:r><w:delText>GELOESCHT</w:delText></w:r></w:del>'))
    d.add_paragraph("VOR_LOGO")
    d.add_picture(io.BytesIO(png(120, 60)), width=Inches(1))
    d.add_paragraph("VOR_BILD")
    d.add_picture(io.BytesIO(png(900, 600)), width=Inches(5))
    d.add_paragraph("NACH_BILD Mit freundlichen Grüßen")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def pptx() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "FOLIE1 Tumorboard"
    s1.placeholders[1].text = "Patient 62 J., pT2 pN0 M0"
    s1.notes_slide.notes_text_frame.text = "NOTIZ1 intern"
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "FOLIE2 Labor"
    tbl = s2.shapes.add_table(len(LAB), 4, Inches(0.5), Inches(1.5), Inches(9), Inches(3)).table
    for r, row in enumerate(LAB):
        for c, val in enumerate(row):
            tbl.cell(r, c).text = val
    prs.slides.add_slide(prs.slide_layouts[6])  # empty slide
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def xlsx(big_rows: int = 0, uncached_formula: bool = False) -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Labor"
    for row in LAB:
        ws.append(row)
    if uncached_formula:
        ws["F1"] = 2
        ws["F2"] = "=F1*2"  # openpyxl stores no cached result
    ws2 = wb.create_sheet("Medikation & Plan")
    ws2.merge_cells("A1:C1")
    ws2["A1"] = "VERBUNDEN Medikation"
    ws2.append(["Ramipril", "5 mg", "1-0-0"])
    if big_rows:
        ws3 = wb.create_sheet("Gross")
        for i in range(big_rows):
            ws3.append([f"Z{i}", i, i * 2, "x"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def odt() -> bytes:
    from odfdo import Document, Header, Paragraph

    doc = Document("text")
    doc.body.clear()
    doc.body.append(Header(1, "ODT Titel"))
    doc.body.append(Paragraph("ODT Text Kalium 5,4 mmol/l"))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
