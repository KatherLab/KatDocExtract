# Docling-Notizen (Meilenstein 0)

Stand: 2026-12-14 · geprüft mit `spikes/docling_probe.py` gegen den installierten Quellcode.
Messrechner: Apple M5 Pro (18 Kerne), macOS, **CPU erzwungen** (`AcceleratorDevice.CPU`).
Die Zielhardware (8 vCPU x86) ist langsamer; die Laufzeiten unten sind eine Untergrenze und
müssen in Meilenstein 6 auf der Zielhardware nachgemessen werden.

| Paket | Version | Lizenz |
|---|---|---|
| docling-slim | 2.158.0 | MIT |
| docling-core | 2.110.0 | MIT |
| docling-parse | 7.29.1 | MIT |
| docling-ibm-models | 4.0.5 | MIT |
| torch | 2.15.0 | BSD-3 |
| pypdfium2 | 5.15.2 | BSD-3 / Apache-2.0 |

Nachvollziehen:

```bash
uv venv --python 3.12 spikes/.venv
uv pip install --python spikes/.venv/bin/python \
  "docling-slim[convert-core,format-office,format-opendocument,format-email,format-web,format-pdf,models-local]==2.158.0" \
  reportlab opencv-python-headless
spikes/.venv/bin/python spikes/docling_probe.py        # alle Abschnitte
```

## 1. Paketstruktur

- `docling` ist ein Meta-Paket (5 kB) = `docling-slim[standard]`. `standard` zieht RapidOCR,
  Chunking, LaTeX, iWork, Service-Client und CLI mit – brauchen wir nicht.
- **Gewählt:** `docling-slim[convert-core,format-office,format-opendocument,format-email,format-web,format-pdf,models-local]`.
  87 Pakete, venv 987 MB, davon torch 580 MB (macOS-arm64-Wheel). Für das Linux-Image den
  CPU-Index von PyTorch verwenden, sonst kommen die CUDA-Bibliotheken (mehrere GB) mit.
- Nicht installiert und nicht nötig: alle OCR-Engines, Audio/Whisper, VLM-Laufzeiten, Playwright.
- EPUB braucht kein eigenes Extra (Backend nutzt `beautifulsoup4` aus `format-web`).
- Laut mitgelieferter Doku (`docling/.agents/skills/docling/references/slim-packaging.md`)
  braucht das Tabellenmodell OpenCV, das sonst über RapidOCR hereinkommt. Im Spike lief
  TableFormer mit zusätzlich installiertem `opencv-python-headless`; ob es ohne geht, ist
  **nicht geprüft**. Lizenz der Wheels (bündeln FFmpeg/LGPL) vor Aufnahme klären.
- Modell-Artefakte: `docling.utils.model_downloader.download_models(output_dir=…, with_layout=True,
  with_tableformer=True, <alle anderen>=False)` → 701 MB (`docling-layout-heron` 164 MB,
  `docling-layout-heron-onnx` 163 MB, `docling-models` 342 MB). Ob die ONNX-Variante weggelassen
  werden kann, ist offen (spart 163 MB). CLI-Entsprechung `docling-tools models download` braucht das Extra `cli`.

## 2. Verwendete APIs (aktuelle Namen)

```python
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling.datamodel.base_models import InputFormat, ConversionStatus
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.datamodel.backend_options import PdfBackendOptions
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling_core.types.doc.document import ContentLayer

opts = PdfPipelineOptions(
    do_ocr=False, do_table_structure=True,
    do_code_enrichment=False, do_formula_enrichment=False,
    do_picture_classification=False, do_picture_description=False,
    artifacts_path=Path("/models"),
    accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=4),
)
conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(
    pipeline_options=opts,
    backend_options=PdfBackendOptions(do_char_normalization=False),
)})
conv.initialize_pipeline(InputFormat.PDF)            # Modelle vorladen
res = conv.convert(path, page_range=(3, 4), raises_on_error=False)
res.document.export_to_markdown(page_no=3, included_content_layers=set(ContentLayer))
```

Abweichungen von älteren Beispielen:

- `format_options` braucht `InputFormat`-Schlüssel und `FormatOption`-Werte (seit 2.81).
- Standard-Backend für PDF ist `ThreadedDoclingParseDocumentBackend`, Standard-Pipeline `StandardPdfPipeline`.
- `do_ocr=True` ist der Standard, die Engine-Wahl ist `OcrAutoOptions`. Wir setzen `do_ocr=False`.
- Kopf-/Fußzeilen und Notizen liegen in **Content-Layern** (`body`, `furniture`, `background`,
  `invisible`, `notes`). `export_to_markdown()` gibt standardmäßig nur `body` aus.
- `page_range` ist ein **zusammenhängendes** Tupel `(von, bis)`, 1-basiert. Es gibt kein beliebiges Seiten-Subset.
- Ausgehende Verbindungen sind standardmäßig gesperrt (`enable_remote_services=False`,
  Backends: `enable_remote_fetch=False`, `fetch_images=False`).
- Docling kennt inzwischen selbst `DOC`, `RTF`, `PPT`, `XLS` (interne Konvertierung über
  LibreOffice, `DOCLING_LIBREOFFICE_CMD`) sowie `ODT/ODS/ODP` **nativ** (odfdo), `EMAIL` (eml/msg), `EPUB`.

## 3. Ergebnisse je Annahme

| Annahme im Brief | Ergebnis |
|---|---|
| DOCX/PPTX/XLSX/HTML/CSV/MD/EPUB/EML direkt | ✅ alle `SUCCESS`, 1–60 ms pro Datei |
| ODT/ODS/ODP nur über LibreOffice | ❌ **Abweichung:** Docling liest ODF nativ (ODT geprüft, ODS/ODP ungeprüft) |
| DOC/PPT/XLS/RTF | ⚠️ nicht geprüft – LibreOffice ist auf dem Messrechner nicht installiert |
| MSG | ⚠️ nicht geprüft (keine synthetische MSG-Datei erzeugbar ohne Outlook-Tooling) |
| OCR komplett aus | ✅ `do_ocr=False`; Scan-Seite ergibt dann leeres Markdown, `confidence.pages[n].parse_score = NaN` |
| Seiten-Subset | ⚠️ nur zusammenhängende Bereiche (s. o.) |
| Zweispaltige Lesereihenfolge | ✅ korrekt (alle linken Absätze vor allen rechten) |
| Tabellen als GFM | ✅ `TableItem.export_to_markdown(doc)` |
| Verbundene Zellen | ⚠️ GFM **wiederholt** den Zelltext in jeder Spalte; `export_to_html(doc)` liefert korrektes `colspan`. Spans stehen in `table.data.table_cells[i].row_span/col_span` → daran HTML-Ausgabe festmachen |
| Zahlen/Einheiten digital exakt | ⚠️ `12,0 – 16,0` wurde zu `12,0 - 16,0` normalisiert. Mit `PdfBackendOptions(do_char_normalization=False)` bleibt der Halbgeviertstrich erhalten ✅ |
| DOCX-Kopf-/Fußzeile | ✅ vorhanden, aber im Layer `furniture` → explizit einschließen |
| DOCX-Textfeld | ✅ im Body |
| Nachverfolgte Änderungen | ✅ Einfügung enthalten, Löschung nicht (= „Änderungen angenommen“) |
| Position eingebetteter Bilder (DOCX) | ✅ `PictureItem` steht in `iterate_items()` an der richtigen Stelle, `pic.get_image(doc)` liefert das PIL-Bild (1000×700). Markdown-Platzhalter über `image_placeholder=` frei wählbar |
| Bildregionen auf gemischten PDF-Seiten | ❌ **Abweichung:** der eingefügte Screenshot erscheint nicht in `doc.pictures` (auch nicht mit `generate_picture_images=True`). Textelemente haben aber Bounding-Boxen (`item.prov[0].bbox`) |
| Scanner-OCR-Ebene | Docling gibt den schlechten unsichtbaren Text ungeprüft aus. pypdfium2 erkennt die Seite sicher: Bildfläche 100 %, `FPDFTextObj_GetTextRenderMode == 3` |
| PPTX: eine Seite pro Folie | ✅ `doc.pages` = Folien, `export_to_markdown(page_no=n)`; Notizen im Layer `notes` |
| XLSX: `## Blatt: <Name>` | ⚠️ Blattname steht nur als `GroupItem.name`, nicht im Markdown → eigener Renderer. Ein Blatt = eine „Seite“. Docling zerlegt ein Blatt in mehrere Tabellen (Zellcluster); weit entfernte Zellen werden eigene Tabellen (Randbereiche also bereits abgeschnitten) |
| XLSX: Formeln → Werte | ⚠️ Gecachte Werte werden ausgegeben. Eine Formelzelle **ohne** gecachten Wert (z. B. von openpyxl geschrieben) fehlt kommentarlos |
| HTML: Skripte/Styles entfernt | ✅ |
| EML: Header + Text | ✅ (Datum wird nach UTC-ISO umgeschrieben: `2026-04-06T08:00:00+00:00` statt `10:00 +0200`) |
| EML: Anhänge rekursiv | ❌ Docling verarbeitet keine Anhänge (`list_attachments` listet nur Namen) → eigene Implementierung |
| Verschlüsseltes PDF | ✅ pypdfium2 wirft `PdfiumError … Incorrect password`; Docling meldet `FAILURE` |
| PDF mit Rechteeinschränkung | ✅ wird von beiden gelesen |
| Offline | ✅ `artifacts_path` + `HF_HUB_OFFLINE=1`, im Test mit gesperrtem `socket.connect` |
| Pipeline-Init | 6,6 s einmalig |

## 4. Laufzeiten (CPU, M5 Pro)

| Messung | Ergebnis |
|---|---|
| Digitales PDF, 10 Seiten, 20 Tabellen, 4 Threads | 5,5 s (0,55 s/Seite) |
| dasselbe ohne TableFormer | 2,1 s (0,21 s/Seite) |
| 8 Seiten als 4 Bereiche, Prozesspool 1 / 2 / 4 Worker (je 2 Threads) | 5,3 s / 3,4 s / 2,4 s |
| 8 Seiten als 4 Bereiche, 4 Threads, ein geteilter Converter | 2,9 s |
| pypdfium2: 4 Seiten klassifizieren | 17 ms |
| pypdfium2: A4-Seite mit 200 dpi rendern | 5 ms |

- Mehrere Prozesse (`spawn`, Converter im Initializer) funktionieren. Die Skalierung ist sublinear
  (2,2-fach bei 4 Workern), weil Parser- und Torch-Threads konkurrieren.
- Ein geteilter Converter in mehreren Threads lief fehlerfrei und kaum langsamer als der Prozesspool.
  Thread-Sicherheit ist damit beobachtet, nicht garantiert.
- **Risiko:** Das Ziel „10 Seiten digital mit Tabellen < 5 s p50“ wird auf dem M5 nur mit Parallelisierung
  erreicht. Auf 8 vCPU x86 ist es ohne Messung nicht gesichert. TableFormer kostet rund 60 % der Zeit.

## 5. Folgen für den Plan

1. **LibreOffice schrumpft** auf DOC/PPT/XLS/RTF (+ ODG → PDF). ODT/ODS/ODP gehen direkt an Docling.
   Offen: Doclings eingebaute Konvertierung (`soffice` pro Datei) gegen den warmen `unoserver`-Prozess
   messen und Makro-/Profil-Isolation prüfen, bevor wir uns entscheiden.
2. **Seiten-Subset:** digitale Seiten zu zusammenhängenden Läufen gruppieren und diese Läufe parallel
   an den Pool geben. Das ergibt die Parallelisierung gleich mit.
3. **Gemischte Seiten:** Bildregionen aus pypdfium2 (`get_objects` + `get_bounds`), per VLM lesen und
   anhand der Docling-Bounding-Boxen in Lesereihenfolge einsetzen. Nicht auf `doc.pictures` verlassen.
4. **Treue:** `do_char_normalization=False` ist Pflicht.
5. **Tabellen:** HTML genau dann, wenn eine Zelle `row_span > 1` oder `col_span > 1` hat.
6. **XLSX/E-Mail:** eigener dünner Renderer bzw. eigener MIME-Walker um Docling herum.
7. **XLSX-Formeln ohne gecachten Wert:** als Warnung in `x_extraction.warnings` melden (per openpyxl erkennbar).

## 6. Noch offen

- DOC/PPT/XLS/RTF, MSG, ODS/ODP praktisch prüfen (braucht LibreOffice bzw. Testdateien).
- OpenCV-Abhängigkeit und Lizenz der Wheels; ONNX-Layoutmodell weglassen.
- Größe des Linux-Images mit CPU-Torch.
- Laufzeiten auf der Zielhardware.

## 7. Nachtrag Meilenstein 2 (im Container geprüft, LibreOffice 26.8.3, Debian trixie)

- **DOC, XLS, PPT, RTF:** über LibreOffice nach OOXML, dann Docling. Inhalte, Tabellen, Kopf-/Fußzeilen
  und eingebettete Bilder kommen an (Tests `test_legacy_*`).
- **ODS und ODP:** Docling liest beide nativ. ODP hat keine Seitenprovenienz; Folien sind Gruppen
  `slide-N` auf oberster Ebene und werden darüber zu Seiten.
- **Kein warmer LibreOffice-Prozess nötig:** Eine Konvertierung dauert kalt 0,16–0,2 s inklusive
  Prozessstart und Wegwerfprofil. Damit entfällt `unoserver` samt Neustart- und Überwachungslogik;
  jede Konvertierung läuft isoliert, mit Timeout und Abbruch der Prozessgruppe.
- **Doclings eigene LibreOffice-Aufrufe sind abgeschaltet** (`msword_backend.get_docx_to_pdf_converter`
  wird im Worker ersetzt). Sonst würde Docling bei jedem DOCX mit DrawingML-Formen LibreOffice starten
  und rendern. Folge: Text in Formen/SmartArt, den Docling nicht nativ liest, fehlt.
- **Kopf-/Fußzeilen:** Gruppen `page header` / `page footer` im Layer `furniture`; wir setzen Kopfzeilen
  vor und Fußzeilen hinter den Text.
- **LibreOffice verändert Struktur:** Zwei direkt aufeinanderfolgende Tabellen wurden beim Weg
  DOCX → DOC → DOCX zu einer Tabelle mit verbundenen Zellen (dann HTML-Ausgabe). Inhalte bleiben erhalten.
- **Leere ODP-Folie:** bekommt den Titel `page3` (automatischer Folienname) – ein erfundener Inhalt,
  bisher nicht gefiltert.
- **XLSX-Zahlen:** Docling gibt Rohwerte aus (`5.4`, `2026-04-03`), nicht die Excel-Darstellung
  (`5,40`, `03.04.2026`). Prozentformate werden angewandt. Als Text gespeicherte Werte bleiben exakt.
- **Image:** Laufzeit-Image 1,06 GB (ohne Torch und Modelle, die mit Meilenstein 4 dazukommen).
