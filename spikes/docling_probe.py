"""Docling-Spike (Meilenstein 0): prüft die Annahmen des v2-Briefs gegen docling 2.158.0.

Aufruf (isolierte Umgebung, siehe docs/docling-notes.md):

    spikes/.venv/bin/python spikes/docling_probe.py [abschnitt ...]

Abschnitte: gen, formats, docx, xlsx, pptx, pdf, offline, mp  (Standard: alle)

Alle Testdokumente sind synthetisch und werden unter spikes/out/ erzeugt.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
import traceback
import zipfile
from email.message import EmailMessage
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
MODELS = HERE / ".models"
RESULTS: dict[str, object] = {}

LAB = [
    ("Parameter", "Wert", "Einheit", "Referenz"),
    ("Hämoglobin", "13,4", "g/dl", "12,0 – 16,0"),
    ("Kalium", "5,4", "mmol/l", "3,5 – 5,1"),
    ("CRP", "< 0,5", "mg/dl", "≤ 0,5"),
    ("Kreatinin", "88", "µmol/l", "45 – 84"),
    ("Temperatur", "38,2", "°C", "36,5 ± 0,5"),
]
BODY = (
    "Sehr geehrte Frau Kollegin, wir berichten über Herrn Max Mustermann, geb. 01.02.1960, "
    "der sich vom 03.04.2026 bis 09.04.2026 in unserer stationären Behandlung befand. "
    "Größe 1,82 m, Gewicht 84,5 kg, RR 135/85 mmHg, Übelkeit ≥ 3 Tage, Maßnahme: Flüssigkeit."
)


def record(key: str, value: object) -> None:
    RESULTS[key] = value
    print(f"[{key}] {json.dumps(value, ensure_ascii=False, default=str)[:1500]}", flush=True)


def probe(name: str):
    def deco(fn):
        def run():
            t0 = time.perf_counter()
            try:
                fn()
            except Exception as exc:  # Spike: Fehler sind Ergebnisse
                record(f"{name}.ERROR", f"{type(exc).__name__}: {exc}")
                traceback.print_exc()
            record(f"{name}.seconds", round(time.perf_counter() - t0, 2))

        run.__name__ = name
        return run

    return deco


# --------------------------------------------------------------------------- Generatoren


def _scan_image(text_lines: list[str], size=(1000, 700)):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 30)
    except OSError:
        font = ImageFont.load_default(30)
    for i, line in enumerate(text_lines):
        d.text((40, 40 + i * 50), line, fill="black", font=font)
    return img


def gen_docx(path: Path) -> None:
    import docx
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.shared import Inches

    d = docx.Document()
    sec = d.sections[0]
    sec.header.paragraphs[0].text = "KOPFZEILE Universitätsklinikum Musterstadt · Klinik für Innere Medizin"
    sec.footer.paragraphs[0].text = "FUSSZEILE Tel. 0123 456-789 · Seite 1"
    d.add_heading("Arztbrief", level=1)
    d.add_paragraph(BODY)
    d.add_heading("Diagnosen", level=2)
    for item in ["Hyperkaliämie (5,4 mmol/l)", "Arterielle Hypertonie", "Z. n. Appendektomie 1985"]:
        d.add_paragraph(item, style="List Bullet")
    d.add_heading("Labor", level=2)
    t = d.add_table(rows=len(LAB), cols=4)
    for r, row in enumerate(LAB):
        for c, val in enumerate(row):
            t.cell(r, c).text = val
    # Tabelle mit verbundenen Zellen
    t2 = d.add_table(rows=3, cols=3)
    t2.cell(0, 0).merge(t2.cell(0, 2)).text = "VERBUNDEN Medikation bei Entlassung"
    for r, row in enumerate([("Ramipril", "5 mg", "1-0-0"), ("Metformin", "1000 mg", "1-0-1")], 1):
        for c, val in enumerate(row):
            t2.cell(r, c).text = val
    # Nachverfolgte Änderungen + Kommentar-ähnlicher Text
    p = d.add_paragraph("Änderungstest: ")
    p._p.append(
        parse_xml(
            f'<w:ins {nsdecls("w")} w:id="1" w:author="A" w:date="2026-01-01T00:00:00Z">'
            "<w:r><w:t>EINGEFUEGT</w:t></w:r></w:ins>"
        )
    )
    p._p.append(
        parse_xml(
            f'<w:del {nsdecls("w")} w:id="2" w:author="A" w:date="2026-01-01T00:00:00Z">'
            "<w:r><w:delText>GELOESCHT</w:delText></w:r></w:del>"
        )
    )
    # Textfeld (DrawingML wps:txbx)
    p2 = d.add_paragraph()
    r = p2.add_run()
    r._r.append(
        parse_xml(
            '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
            'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
            'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
            '<mc:Choice Requires="wps"><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">'
            '<wp:extent cx="2000000" cy="500000"/><wp:docPr id="77" name="Textfeld 1"/>'
            '<a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
            '<wps:wsp><wps:cNvSpPr txBox="1"/><wps:spPr><a:xfrm><a:off x="0" y="0"/>'
            '<a:ext cx="2000000" cy="500000"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></wps:spPr>'
            "<wps:txbx><w:txbxContent><w:p><w:r><w:t>TEXTFELD Patient: Mustermann, Max</w:t></w:r></w:p>"
            "</w:txbxContent></wps:txbx><wps:bodyPr/></wps:wsp></a:graphicData></a:graphic>"
            "</wp:inline></w:drawing></mc:Choice></mc:AlternateContent>"
        )
    )
    d.add_paragraph("VOR_BILD Es folgt der eingescannte Fremdbefund.")
    buf = io.BytesIO()
    _scan_image(["SCAN Radiologischer Befund", "Thorax in 2 Ebenen: kein Infiltrat.", "Herzgröße 14,2 cm"]).save(
        buf, "PNG"
    )
    buf.seek(0)
    d.add_picture(buf, width=Inches(5))
    d.add_paragraph("NACH_BILD Mit freundlichen kollegialen Grüßen")
    d.save(str(path))


def gen_pptx(path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "FOLIE1 Tumorboard"
    s1.placeholders[1].text = "Patient 62 J., pT2 pN0 M0\nEmpfehlung: Nachsorge"
    s1.notes_slide.notes_text_frame.text = "NOTIZ1 Nur intern besprechen."
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "FOLIE2 Labor"
    tbl = s2.shapes.add_table(len(LAB), 4, Inches(0.5), Inches(1.5), Inches(9), Inches(3)).table
    for r, row in enumerate(LAB):
        for c, val in enumerate(row):
            tbl.cell(r, c).text = val
    prs.save(str(path))


def gen_xlsx(path: Path) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Labor"
    for row in LAB:
        ws.append(row)
    ws["F2"] = 2
    ws["F3"] = 3
    ws["F4"] = "=F2+F3"  # openpyxl schreibt KEINEN gecachten Wert
    ws2 = wb.create_sheet("Medikation")
    ws2.merge_cells("A1:C1")
    ws2["A1"] = "VERBUNDEN Medikation"
    ws2.append(["Ramipril", "5 mg", "1-0-0"])
    ws2["H40"] = "WEIT_WEG"
    wb.save(str(path))


def gen_pdfs(out: Path) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.pdfgen import canvas
    from reportlab.platypus import (
        BaseDocTemplate,
        Frame,
        PageBreak,
        PageTemplate,
        Paragraph,
        Table,
        TableStyle,
    )

    styles = getSampleStyleSheet()
    W, H = A4

    def furniture(c, _doc):
        c.setFont("Helvetica", 8)
        c.drawString(40, H - 30, "KOPFZEILE Universitätsklinikum Musterstadt")
        c.drawString(40, 25, f"FUSSZEILE Seite {c.getPageNumber()}")

    def table():
        t = Table(LAB)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
        return t

    def merged_table():
        data = [["VERBUNDEN Medikation", "", ""], ["Ramipril", "5 mg", "1-0-0"], ["Metformin", "1000 mg", "1-0-1"]]
        t = Table(data)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("SPAN", (0, 0), (2, 0))]))
        return t

    # 1) zweispaltig + Tabellen, 10 Seiten (für Laufzeit)
    def build(path: Path, pages: int):
        doc = BaseDocTemplate(str(path), pagesize=A4)
        gap = 20
        cw = (W - 80 - gap) / 2
        frames = [Frame(40, 50, cw, H - 110, id="l"), Frame(40 + cw + gap, 50, cw, H - 110, id="r")]
        doc.addPageTemplates([PageTemplate(id="two", frames=frames, onPage=furniture)])
        story = []
        for p in range(pages):
            story.append(Paragraph(f"Abschnitt {p + 1} Anamnese", styles["Heading2"]))
            for i in range(6):
                story.append(Paragraph(f"LINKS{p + 1}.{i} {BODY}", styles["BodyText"]))
            story.append(table())
            for i in range(5):
                story.append(Paragraph(f"RECHTS{p + 1}.{i} {BODY}", styles["BodyText"]))
            story.append(merged_table())
            story.append(PageBreak())
        doc.build(story)

    build(out / "digital_10p.pdf", 10)

    # 2) gemischt: S1 digital, S2 ganzseitiger Scan, S3 digital + eingefügtes Bild, S4 Scan mit unsichtbarem Text
    scan = out / "_scan.png"
    _scan_image(
        ["SCAN Entlassbrief", "Kalium 5,4 mmol/l", "Kreatinin 88 µmol/l", "Befund: unauffällig"], size=(1654, 2339)
    ).save(scan)
    shot = out / "_shot.png"
    _scan_image(["SCREENSHOT Laborwerte", "Natrium 139 mmol/l"], size=(900, 300)).save(shot)
    c = canvas.Canvas(str(out / "mixed_4p.pdf"), pagesize=A4)
    c.setFont("Helvetica", 11)
    c.drawString(60, H - 80, "DIGITAL1 Dies ist eine digitale Seite mit Kalium 5,4 mmol/l.")
    c.showPage()
    c.drawImage(str(scan), 0, 0, width=W, height=H)
    c.showPage()
    c.drawString(60, H - 80, "DIGITAL3 Text oberhalb des eingefügten Screenshots.")
    c.drawImage(str(shot), 60, H - 300, width=450, height=150)
    c.drawString(60, H - 340, "DIGITAL3 Text unterhalb des Screenshots.")
    c.showPage()
    c.drawImage(str(scan), 0, 0, width=W, height=H)
    t = c.beginText(60, H - 80)
    t.setTextRenderMode(3)  # unsichtbar (Scanner-OCR-Ebene)
    t.setFont("Helvetica", 11)
    t.textLine("SCAN Entlassbnef Kaliurn 5.4 mmoI/l")  # absichtlich schlechte OCR
    c.drawText(t)
    c.showPage()
    c.save()

    # 3) verschlüsselt
    from reportlab.lib.pdfencrypt import StandardEncryption

    c = canvas.Canvas(str(out / "encrypted.pdf"), encrypt=StandardEncryption("geheim", canPrint=0))
    c.drawString(60, 700, "GEHEIM")
    c.save()
    c = canvas.Canvas(str(out / "restricted.pdf"), encrypt=StandardEncryption("", ownerPassword="o", canCopy=0))
    c.drawString(60, 700, "EINGESCHRAENKT lesbar ohne Passwort")
    c.save()


def gen_misc(out: Path) -> None:
    (out / "t.html").write_text(
        "<html><head><title>T</title><style>p{color:red}</style><script>alert('SKRIPT')</script></head>"
        "<body><h1>HTML Befund</h1><p>Kalium 5,4 mmol/l</p><table><tr><th>A</th><th>B</th></tr>"
        "<tr><td colspan='2'>VERBUNDEN</td></tr><tr><td>1</td><td>2</td></tr></table></body></html>",
        encoding="utf-8",
    )
    (out / "t.csv").write_text("\n".join(";".join(r) for r in LAB), encoding="utf-8")
    (out / "t.md").write_text("# MD Titel\n\nText mit µ und ß.\n", encoding="utf-8")
    msg = EmailMessage()
    msg["From"] = "arzt@example.org"
    msg["To"] = "kollegin@example.org"
    msg["Subject"] = "BETREFF Befundübermittlung"
    msg["Date"] = "Mon, 06 Apr 2026 10:00:00 +0200"
    msg.set_content("MAILTEXT Anbei der Befund. Kalium 5,4 mmol/l.")
    msg.add_attachment((out / "t.docx").read_bytes(), maintype="application", subtype="octet-stream", filename="befund.docx")
    (out / "t.eml").write_bytes(bytes(msg))
    with zipfile.ZipFile(out / "t.epub", "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr(
            "c.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">x</dc:identifier>'
            "<dc:title>EPUB Titel</dc:title><dc:language>de</dc:language></metadata>"
            '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="c1"/></spine></package>',
        )
        z.writestr(
            "c1.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>K1</title></head>'
            "<body><h1>EPUB Kapitel</h1><p>Kalium 5,4 mmol/l</p></body></html>",
        )
    try:
        from odfdo import Document, Header, Paragraph

        odt = Document("text")
        odt.body.clear()
        odt.body.append(Header(1, "ODT Titel"))
        odt.body.append(Paragraph("ODT Text Kalium 5,4 mmol/l"))
        odt.save(str(out / "t.odt"))
    except Exception as exc:
        record("gen.odt.ERROR", repr(exc))


@probe("gen")
def p_gen():
    OUT.mkdir(exist_ok=True)
    gen_docx(OUT / "t.docx")
    gen_pptx(OUT / "t.pptx")
    gen_xlsx(OUT / "t.xlsx")
    gen_pdfs(OUT)
    gen_misc(OUT)
    record("gen.files", sorted(p.name for p in OUT.iterdir()))


# --------------------------------------------------------------------------- Probes


def _simple_converter():
    from docling.document_converter import DocumentConverter

    return DocumentConverter()


def _md(doc, **kw) -> str:
    return doc.export_to_markdown(**kw)


@probe("formats")
def p_formats():
    from importlib.metadata import version

    record("versions", {p: version(p) for p in ["docling-slim", "docling-core", "docling-parse", "docling-ibm-models", "torch", "pypdfium2"]})
    conv = _simple_converter()
    for name in ["t.docx", "t.pptx", "t.xlsx", "t.html", "t.csv", "t.md", "t.eml", "t.epub", "t.odt"]:
        t0 = time.perf_counter()
        try:
            res = conv.convert(OUT / name)
            md = _md(res.document)
            (OUT / f"{name}.md").write_text(md, encoding="utf-8")
            record(
                f"formats.{name}",
                {
                    "status": str(res.status),
                    "s": round(time.perf_counter() - t0, 3),
                    "chars": len(md),
                    "pages": len(res.document.pages),
                    "tables": len(res.document.tables),
                    "pictures": len(res.document.pictures),
                    "head": md[:160],
                },
            )
        except Exception as exc:
            record(f"formats.{name}", f"FEHLER {type(exc).__name__}: {exc}")
    md = (OUT / "t.html.md").read_text()
    record("formats.html.script_removed", "SKRIPT" not in md and "color:red" not in md)
    md = (OUT / "t.eml.md").read_text()
    record("formats.eml", {k: (k in md) for k in ["BETREFF", "arzt@example.org", "MAILTEXT", "befund.docx", "Arztbrief"]})


@probe("docx")
def p_docx():
    from docling_core.types.doc import ImageRefMode
    from docling_core.types.doc.document import ContentLayer

    res = _simple_converter().convert(OUT / "t.docx")
    doc = res.document
    md_body = _md(doc)
    md_all = _md(doc, included_content_layers=set(ContentLayer))
    record("docx.layers", [c.value for c in ContentLayer])
    keys = ["KOPFZEILE", "FUSSZEILE", "TEXTFELD", "EINGEFUEGT", "GELOESCHT", "VERBUNDEN", "µmol/l", "36,5 ± 0,5", "≤ 0,5", "°C"]
    record("docx.in_body_md", {k: k in md_body for k in keys})
    record("docx.in_all_layers_md", {k: k in md_all for k in keys})
    # Position des eingebetteten Bildes im Dokumentmodell / Markdown
    i_before, i_img, i_after = md_body.find("VOR_BILD"), md_body.find("<!-- image -->"), md_body.find("NACH_BILD")
    record("docx.image_placeholder_order_ok", 0 <= i_before < i_img < i_after)
    pics = []
    for pic in doc.pictures:
        img = pic.get_image(doc)
        pics.append({"ref": pic.self_ref, "has_image": img is not None, "size": getattr(img, "size", None), "layer": str(pic.content_layer)})
    record("docx.pictures", pics)
    # Reihenfolge über iterate_items: wo steht das Bild?
    seq = [(type(it).__name__, getattr(it, "text", "")[:25]) for it, _ in doc.iterate_items()]
    record("docx.item_sequence_tail", seq[-6:])
    # Tabelle mit verbundenen Zellen: GFM vs. HTML
    t = doc.tables[1]
    record("docx.merged_table.md", t.export_to_markdown(doc))
    record("docx.merged_table.html", t.export_to_html(doc))
    record("docx.merged_table.spans", [(c.text, c.row_span, c.col_span) for c in t.data.table_cells][:3])
    # Lässt sich ein Bild-Platzhalter gezielt ersetzen? (pro Bild eigener Marker)
    custom = _md(doc, image_placeholder="[[KATDOC_IMG]]", image_mode=ImageRefMode.PLACEHOLDER)
    record("docx.custom_placeholder_count", custom.count("[[KATDOC_IMG]]"))
    (OUT / "t.docx.all.md").write_text(md_all, encoding="utf-8")


@probe("xlsx")
def p_xlsx():
    res = _simple_converter().convert(OUT / "t.xlsx")
    doc = res.document
    md = _md(doc)
    record("xlsx.md", md)
    record("xlsx.pages", len(doc.pages))
    record("xlsx.formula", {"has_formula_text": "=F2+F3" in md, "has_value_5": "| 5 " in md})
    record("xlsx.groups", [(type(it).__name__, getattr(it, "name", None) or getattr(it, "text", "")[:30]) for it, _ in doc.iterate_items(with_groups=True)][:12])
    record("xlsx.far_cell", "WEIT_WEG" in md)


@probe("pptx")
def p_pptx():
    from docling_core.types.doc.document import ContentLayer

    doc = _simple_converter().convert(OUT / "t.pptx").document
    record("pptx.pages", len(doc.pages))
    per_page = {no: _md(doc, page_no=no)[:120] for no in doc.pages}
    record("pptx.per_page_md", per_page)
    record("pptx.notes_in_body", "NOTIZ1" in _md(doc))
    record("pptx.notes_in_all_layers", "NOTIZ1" in _md(doc, included_content_layers=set(ContentLayer)))


def _pdf_converter(artifacts: Path | None = None, tables: bool = True, threads: int = 4):
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    opts = PdfPipelineOptions(
        do_ocr=False,
        do_table_structure=tables,
        do_code_enrichment=False,
        do_formula_enrichment=False,
        do_picture_classification=False,
        do_picture_description=False,
        accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=threads),
    )
    if artifacts is not None:
        opts.artifacts_path = artifacts
    return DocumentConverter(allowed_formats=[InputFormat.PDF], format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})


@probe("pdf")
def p_pdf():
    import pypdfium2 as pdfium
    from docling.document_converter import PdfFormatOption
    from docling_core.types.doc.document import ContentLayer

    record("pdf.default_backend", PdfFormatOption().backend.__name__)
    record("pdf.default_pipeline", PdfFormatOption().pipeline_cls.__name__)
    art = MODELS if MODELS.exists() else None
    t0 = time.perf_counter()
    conv = _pdf_converter(art)
    conv.initialize_pipeline(__import__("docling.datamodel.base_models", fromlist=["InputFormat"]).InputFormat.PDF)
    record("pdf.init_seconds", round(time.perf_counter() - t0, 2))

    for run in (1, 2):
        t0 = time.perf_counter()
        res = conv.convert(OUT / "digital_10p.pdf")
        dt = time.perf_counter() - t0
        record(f"pdf.digital_10p.run{run}", {"s": round(dt, 2), "s_per_page": round(dt / 10, 3), "status": str(res.status)})
    doc = res.document
    record("pdf.timings_keys", list(getattr(res, "timings", {}).keys())[:20])
    p1 = _md(doc, page_no=1)
    (OUT / "digital_p1.md").write_text(p1, encoding="utf-8")
    # Lesereihenfolge zweispaltig: alle LINKS1.* vor allen RECHTS1.*
    li = [p1.find(f"LINKS1.{i}") for i in range(6)]
    ri = [p1.find(f"RECHTS1.{i}") for i in range(5)]
    record("pdf.two_column_order_ok", {"links": li, "rechts": ri, "ok": -1 not in li + ri and li == sorted(li) and max(li) < min(ri)})
    record("pdf.furniture_in_body", {k: k in p1 for k in ["KOPFZEILE", "FUSSZEILE"]})
    p1_all = _md(doc, page_no=1, included_content_layers=set(ContentLayer))
    record("pdf.furniture_in_all_layers", {k: k in p1_all for k in ["KOPFZEILE", "FUSSZEILE"]})
    record("pdf.tables", len(doc.tables))
    record("pdf.table0.md", doc.tables[0].export_to_markdown(doc))
    record("pdf.merged_table.md", doc.tables[1].export_to_markdown(doc))
    record("pdf.merged_table.html", doc.tables[1].export_to_html(doc))
    record("pdf.numbers_exact", {k: k in p1 for k in ["13,4", "5,4", "< 0,5", "µmol/l", "36,5 ± 0,5", "≤ 0,5", "12,0 – 16,0", "135/85 mmHg"]})

    # Ohne Tabellenmodell (Kosten des TableFormer)
    conv_nt = _pdf_converter(art, tables=False)
    conv_nt.convert(OUT / "digital_10p.pdf")
    t0 = time.perf_counter()
    conv_nt.convert(OUT / "digital_10p.pdf")
    record("pdf.digital_10p.no_tables_s", round(time.perf_counter() - t0, 2))

    # Seiten-Subset
    t0 = time.perf_counter()
    res = conv.convert(OUT / "digital_10p.pdf", page_range=(3, 4))
    record("pdf.page_range_3_4", {"s": round(time.perf_counter() - t0, 2), "pages": sorted(res.document.pages), "has_p3": "LINKS3.0" in _md(res.document), "has_p1": "LINKS1.0" in _md(res.document)})

    # Gemischtes PDF: was macht Docling mit Scan-Seiten bei do_ocr=False?
    res = conv.convert(OUT / "mixed_4p.pdf")
    d = res.document
    record("pdf.mixed.per_page", {no: _md(d, page_no=no)[:200] for no in d.pages})
    record("pdf.mixed.pictures", [{"page": p.prov[0].page_no, "bbox": [round(v) for v in p.prov[0].bbox.as_tuple()], "origin": str(p.prov[0].bbox.coord_origin)} for p in d.pictures if p.prov])
    record("pdf.mixed.confidence", {no: {"parse": getattr(c, "parse_score", None), "layout": getattr(c, "layout_score", None)} for no, c in getattr(res.confidence, "pages", {}).items()})

    # pypdfium2: schnelle Seitenanalyse (Klassifikation ohne Docling)
    pdf = pdfium.PdfDocument(OUT / "mixed_4p.pdf")
    info = []
    t0 = time.perf_counter()
    for i, page in enumerate(pdf):
        tp = page.get_textpage()
        text = tp.get_text_bounded()
        imgs = []
        for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE], max_depth=3):
            l, b, r, t = obj.get_bounds()
            imgs.append(round((r - l) * (t - b) / (page.get_width() * page.get_height()), 2))
        modes = set()
        for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT], max_depth=3):
            modes.add(pdfium.raw.FPDFTextObj_GetTextRenderMode(obj.raw))
        info.append({"page": i, "chars": len(text.strip()), "img_area_frac": imgs, "text_render_modes": sorted(modes), "rotation": page.get_rotation()})
    record("pdf.pdfium_classify", {"s": round(time.perf_counter() - t0, 4), "pages": info})
    t0 = time.perf_counter()
    bm = pdf[1].render(scale=200 / 72).to_pil()
    record("pdf.pdfium_render_200dpi", {"s": round(time.perf_counter() - t0, 3), "size": bm.size})

    # Verschlüsselung
    for name in ["encrypted.pdf", "restricted.pdf"]:
        try:
            p = pdfium.PdfDocument(OUT / name)
            record(f"pdf.pdfium.{name}", {"opens": True, "pages": len(p), "text": p[0].get_textpage().get_text_bounded()[:40]})
        except Exception as exc:
            record(f"pdf.pdfium.{name}", f"{type(exc).__name__}: {exc}")
        try:
            r = conv.convert(OUT / name, raises_on_error=False)
            record(f"pdf.docling.{name}", {"status": str(r.status), "errors": [e.error_message[:120] for e in r.errors], "md": _md(r.document)[:60]})
        except Exception as exc:
            record(f"pdf.docling.{name}", f"{type(exc).__name__}: {str(exc)[:200]}")


@probe("offline")
def p_offline():
    from docling.utils.model_downloader import download_models

    t0 = time.perf_counter()
    download_models(
        output_dir=MODELS,
        progress=False,
        with_layout=True,
        with_tableformer=True,
        with_form_field_classifier=False,
        with_code_formula=False,
        with_picture_classifier=False,
        with_rapidocr=False,
    )
    size = sum(f.stat().st_size for f in MODELS.rglob("*") if f.is_file())
    record("offline.download", {"s": round(time.perf_counter() - t0, 1), "mb": round(size / 1e6), "dirs": sorted(p.name for p in MODELS.iterdir())})
    code = (
        "import sys, socket\n"
        "sys.path.insert(0, %r)\n"
        "def deny(*a, **k): raise OSError('NETZWERK GESPERRT')\n"
        "socket.socket.connect = deny\n"
        "import docling_probe as p\n"
        "conv = p._pdf_converter(p.MODELS)\n"
        "res = conv.convert(p.OUT / 'digital_10p.pdf', page_range=(1, 1))\n"
        "print('OFFLINE_OK', str(res.status), len(res.document.tables))\n"
    ) % str(HERE)
    env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HOME=str(OUT / "_empty_hf"))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=600)
    record("offline.run_without_network", {"rc": r.returncode, "out": r.stdout.strip()[-200:], "err": r.stderr.strip()[-400:] if r.returncode else ""})


_CONV = None


def _mp_init():
    global _CONV
    import torch

    torch.set_num_threads(2)
    _CONV = _pdf_converter(MODELS if MODELS.exists() else None, threads=2)
    from docling.datamodel.base_models import InputFormat

    _CONV.initialize_pipeline(InputFormat.PDF)


def _mp_job(rng):
    t0 = time.perf_counter()
    res = _CONV.convert(OUT / "digital_10p.pdf", page_range=rng)
    return os.getpid(), rng, round(time.perf_counter() - t0, 2), str(res.status), len(_md(res.document))


@probe("mp")
def p_mp():
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

    ranges = [(1, 2), (3, 4), (5, 6), (7, 8)]
    for workers in (1, 2, 4):
        with ProcessPoolExecutor(workers, mp_context=mp.get_context("spawn"), initializer=_mp_init) as ex:
            list(ex.map(_mp_job, [(1, 1)] * workers))  # Aufwärmen
            t0 = time.perf_counter()
            out = list(ex.map(_mp_job, ranges))
            record(f"mp.process_pool.{workers}w", {"wall_s": round(time.perf_counter() - t0, 2), "pids": len({o[0] for o in out}), "jobs": [o[1:] for o in out]})
    # Threads im selben Prozess mit einem geteilten Converter
    global _CONV
    _mp_init()
    with ThreadPoolExecutor(4) as ex:
        t0 = time.perf_counter()
        out = list(ex.map(_mp_job, ranges))
        record("mp.threads_shared_converter", {"wall_s": round(time.perf_counter() - t0, 2), "jobs": [o[1:] for o in out]})


ALL = {"gen": p_gen, "formats": p_formats, "docx": p_docx, "xlsx": p_xlsx, "pptx": p_pptx, "offline": p_offline, "pdf": p_pdf, "mp": p_mp}

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for name in sys.argv[1:] or list(ALL):
        print(f"\n===== {name} =====", flush=True)
        ALL[name]()
    (OUT / f"results_{'_'.join(sys.argv[1:]) or 'all'}.json").write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
