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


# ---------- PDF (reportlab, synthetic content only) ----------


def scan_image(lines: list[str], size: tuple[int, int] = (1240, 1754)) -> bytes:
    """A "scanned" page: black text on white, as PNG."""
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(max(18, size[1] // 40))
    for i, line in enumerate(lines):
        draw.text((size[0] // 12, size[1] // 12 + i * size[1] // 20), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _canvas():  # type: ignore[no-untyped-def]
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4, invariant=1)
    c.setFont("Helvetica", 11)
    return c, buf, A4[0], A4[1]


def _image(data: bytes):  # type: ignore[no-untyped-def]
    from reportlab.lib.utils import ImageReader

    return ImageReader(io.BytesIO(data))


def pdf_digital(pages: int = 2) -> bytes:
    """Running header and footer, heading, paragraphs, a ruled table and a table with merged cells."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    height = A4[1]

    def furniture(c, _doc) -> None:  # type: ignore[no-untyped-def]
        c.setFont("Helvetica", 8)
        c.drawString(40, height - 30, "KOPFZEILE Universitätsklinikum Musterstadt")
        c.drawString(40, 25, f"FUSSZEILE Seite {c.getPageNumber()}")

    grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)])
    story: list[object] = []
    for p in range(pages):
        story.append(Paragraph(f"Abschnitt {p + 1} Anamnese", styles["Heading2"]))
        for i in range(3):
            story.append(Paragraph(f"ABSATZ{p + 1}.{i} {BODY}", styles["BodyText"]))
        lab = Table(LAB)
        lab.setStyle(grid)
        story += [lab, Spacer(1, 12), Paragraph(f"Medikation {p + 1} bei Entlassung:", styles["BodyText"])]
        merged = Table(
            [["VERBUNDEN Medikation", "", ""], ["Ramipril", "5 mg", "1-0-0"], ["Metformin", "1000 mg", "1-0-1"]]
        )
        merged.setStyle(TableStyle([*grid.getCommands(), ("SPAN", (0, 0), (2, 0))]))
        story += [merged, PageBreak()]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, invariant=1).build(story, onFirstPage=furniture, onLaterPages=furniture)
    return buf.getvalue()


def pdf_mixed() -> bytes:
    """Page 1 digital, 2 full-page scan, 3 digital with a pasted screenshot, 4 scan with a (bad) invisible OCR layer."""
    c, buf, w, h = _canvas()
    scan = scan_image(["SCAN Entlassbrief", "Kalium 5,4 mmol/l"])
    c.drawString(60, h - 80, "DIGITAL1 Dies ist eine digitale Seite mit Kalium 5,4 mmol/l.")
    c.showPage()
    c.drawImage(_image(scan), 0, 0, width=w, height=h)
    c.showPage()
    c.drawString(60, h - 80, "DIGITAL3 Text oberhalb des eingefügten Screenshots.")
    c.drawImage(_image(scan_image(["SCREENSHOT Natrium 139 mmol/l"], (900, 300))), 60, h - 300, width=450, height=150)
    c.drawString(60, h - 340, "DIGITAL3 Text unterhalb des Screenshots.")
    c.showPage()
    c.drawImage(_image(scan), 0, 0, width=w, height=h)
    text = c.beginText(60, h - 80)
    text.setTextRenderMode(3)  # invisible, like a scanner's OCR layer
    text.setFont("Helvetica", 11)
    text.textLine("SCAN Entlassbnef Kaliurn 5.4 mmoI/l")  # deliberately bad OCR
    c.drawText(text)
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_scan(pages: int = 1, rotate: int = 0) -> bytes:
    """Full-page scans without any text layer. `rotate`: the scan was fed in turned by that many degrees."""
    from PIL import Image

    c, buf, w, h = _canvas()
    for p in range(pages):
        data = scan_image([f"SCAN Seite {p + 1}", "Kalium 5,4 mmol/l"])
        if rotate:
            img = Image.open(io.BytesIO(data)).rotate(-rotate, expand=True).resize((1240, 1754))
            out = io.BytesIO()
            img.save(out, "PNG")
            data = out.getvalue()
        c.drawImage(_image(data), 0, 0, width=w, height=h)
        c.showPage()
    c.save()
    return buf.getvalue()


def pdf_form() -> bytes:
    c, buf, _w, h = _canvas()
    c.drawString(60, h - 80, "FORMULAR Aufnahmebogen der Klinik für Innere Medizin Musterstadt")
    c.drawString(60, h - 120, "Name:")
    c.acroForm.textfield(
        name="name", value="FELDWERT Mustermann", x=160, y=h - 128, width=250, height=20, borderWidth=0
    )
    c.drawString(60, h - 160, "Nüchtern:")
    c.acroForm.checkbox(name="n", checked=True, x=160, y=h - 165, size=14)
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_rotated() -> bytes:
    """A landscape page stored with /Rotate 90: upright when displayed."""
    c, buf, w, _h = _canvas()
    c.setPageRotation(90)
    c.translate(w, 0)
    c.rotate(90)
    for i in range(6):
        c.drawString(60, w - 80 - i * 20, f"GEDREHT Zeile {i} Kalium 5,4 mmol/l und noch etwas Text dazu")
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_figure() -> bytes:
    """A vector chart whose labels are digital text."""
    c, buf, _w, h = _canvas()
    c.drawString(60, h - 80, "GRAFIK Seite mit einem Diagramm, dessen Beschriftung digitaler Text ist.")
    c.rect(100, 400, 400, 250)
    for i, value in enumerate([40, 120, 80, 200]):
        c.setFillColorRGB(0.2, 0.4, 0.8)
        c.rect(140 + i * 90, 430, 50, value, fill=1)
        c.setFillColorRGB(0, 0, 0)
        c.drawString(140 + i * 90, 415, f"ACHSE{i}")
        c.drawString(145 + i * 90, 435 + value, f"WERT{value}")
    c.drawString(60, 360, "GRAFIK Text unter dem Diagramm mit Kalium 5,4 mmol/l.")
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_garbled() -> bytes:
    c, buf, _w, h = _canvas()
    for i in range(10):
        c.drawString(60, h - 80 - i * 20, "Xkcw qzrt bnmpf trwq  hjkl wrtz pfgh xcvb nmqw ")
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_letterhead(pages: int = 3) -> bytes:
    """Digital pages that all carry the same large raster image."""
    c, buf, _w, h = _canvas()
    logo = scan_image(["BRIEFKOPF Klinik Musterstadt"], (900, 320))
    for p in range(pages):
        c.drawImage(_image(logo), 60, h - 160, width=300, height=107)
        c.drawString(60, h - 200, f"BRIEF Seite {p + 1}: Dies ist digitaler Text mit Kalium 5,4 mmol/l.")
        c.showPage()
    c.save()
    return buf.getvalue()


def pdf_with_blank_page() -> bytes:
    c, buf, _w, h = _canvas()
    c.drawString(60, h - 80, "ERSTE Seite mit digitalem Text und Kalium 5,4 mmol/l.")
    c.showPage()
    c.showPage()
    c.drawString(60, h - 80, "DRITTE Seite mit digitalem Text und Natrium 139 mmol/l.")
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_protected(user_password: str) -> bytes:
    """With a user password the file cannot be opened; with only an owner password it is merely restricted."""
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, encrypt=StandardEncryption(user_password, ownerPassword="owner", canCopy=0))
    c.drawString(60, 700, "EINGESCHRAENKT lesbar ohne Passwort, Kalium 5,4 mmol/l")
    c.save()
    return buf.getvalue()


def odg() -> bytes:
    """A minimal OpenDocument drawing with one text box."""
    import zipfile

    ns = (
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
        'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"'
    )
    content = (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {ns} office:version="1.2"><office:body>'
        '<office:drawing><draw:page draw:name="page1">'
        '<draw:frame svg:x="2cm" svg:y="2cm" svg:width="15cm" svg:height="2cm"><draw:text-box>'
        "<text:p>ODG Zeichnung mit Text: Kalium 5,4 mmol/l und Größe 1,82 m</text:p>"
        "</draw:text-box></draw:frame></draw:page></office:drawing></office:body></office:document-content>"
    )
    mime = "application/vnd.oasis.opendocument.graphics"
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
        f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{mime}"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), mime)  # first and uncompressed, as ODF requires
        zf.writestr("content.xml", content, zipfile.ZIP_DEFLATED)
        zf.writestr("META-INF/manifest.xml", manifest, zipfile.ZIP_DEFLATED)
    return buf.getvalue()


# ---------- HTML, EPUB, e-mail, ZIP ----------

HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Befundbericht</title>
<style>p { color: red; } .GEHEIM_STYLE { display: none }</style>
<script>var GEHEIM_SCRIPT = "nicht ausgeben";</script></head>
<body>
<header><p>KOPF Universitätsklinikum Musterstadt</p></header>
<h1>Befundbericht</h1>
<p>Größe 1,82 m, Gewicht 84,5 kg, RR 135/85 mmHg, Übelkeit ≥ 3 Tage, pH &lt; 7,35 &amp; pCO2 &gt; 45.</p>
<ul><li>Hyperkaliämie (5,4 mmol/l)</li><li>Arterielle Hypertonie</li></ul>
<table><tr><th>Parameter</th><th>Wert</th><th>Einheit</th></tr>
<tr><td>Kalium</td><td>5,4</td><td>mmol/l</td></tr><tr><td>CRP</td><td>&lt; 0,5</td><td>mg/dl</td></tr></table>
<table><tr><td colspan="2">VERBUNDEN Medikation</td></tr><tr><td>Ramipril</td><td>5 mg</td></tr></table>
<p>Externes Bild: <img src="http://tracker.invalid/pixel.png" alt="ALT_TEXT"></p>
<script>document.write("GEHEIM_SCRIPT_2")</script>
<footer><p>FUSS Tel. 0123 456-789</p></footer>
</body></html>
"""


def html() -> bytes:
    return HTML.encode("utf-8")


def epub() -> bytes:
    import zipfile

    def chapter(number: int) -> str:
        return (
            '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head>'
            f"<title>Kapitel {number}</title></head><body><h1>Kapitel {number}</h1>"
            f"<p>EPUB{number} Text mit Kalium 5,4 mmol/l und Größe 1,82 m.</p></body></html>"
        )

    opf = (
        '<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        '<dc:identifier id="id">urn:uuid:0</dc:identifier><dc:title>Testbuch</dc:title><dc:language>de</dc:language>'
        '</metadata><manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="c2" href="c2.xhtml" media-type="application/xhtml+xml"/></manifest>'
        '<spine><itemref idref="c1"/><itemref idref="c2"/></spine></package>'
    )
    container = (
        '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip")
        zf.writestr("META-INF/container.xml", container, zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf, zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/c1.xhtml", chapter(1), zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/c2.xhtml", chapter(2), zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def eml(
    attachments: list[tuple[str, bytes, str]] | None = None, *, html_only: bool = False, inner: bytes = b""
) -> bytes:
    """`attachments`: (file name, content, MIME type as claimed by the sender). `inner`: an attached message."""
    import email
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = "Dr. Erika Musterärztin <erika@klinik.example>"
    msg["To"] = "Hausarzt Müller <mueller@praxis.example>"
    msg["Cc"] = "station3@klinik.example"
    msg["Date"] = "Mon, 06 Apr 2026 09:15:00 +0200"
    msg["Subject"] = "Entlassbrief Max Mustermann – Kalium 5,4 mmol/l"
    if html_only:
        msg.set_content("Diese Nachricht benötigt einen HTML-fähigen Client.")
    else:
        msg.set_content("MAILTEXT Sehr geehrter Herr Kollege,\n\nanbei der Brief. Größe 1,82 m, pH < 7,35.\n\nMfG")
    msg.add_alternative(
        "<html><body><p>HTMLTEXT Sehr geehrter Herr Kollege,</p><p>anbei der Brief mit <b>Kalium 5,4 mmol/l</b>, "
        "Größe 1,82 m und einem längeren Absatz, der nur im HTML-Teil steht.</p></body></html>",
        subtype="html",
    )
    for name, content, mime in attachments or []:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(content, maintype=maintype, subtype=subtype, filename=name)
    if inner:
        msg.add_attachment(email.message_from_bytes(inner, policy=email.policy.default))
    return msg.as_bytes()


def zip_archive(files: dict[str, bytes]) -> bytes:
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()
