# PDF-Pipeline (Meilenstein 4)

Stand: 2026-12-14. Gemessen auf Apple M5 Pro (nativ und in der podman-VM, 8 Kerne, aarch64) mit
llama.cpp und `gemma-4-26B-A4B-it` als VLM. Zielhardware (x86_64, vLLM mit Qwen4) ist **nicht** gemessen.

## Ablauf

1. **Klassifikation** jeder Seite mit pdfium im Worker-Prozess (`pipeline/pdf_worker.py`), wenige Millisekunden pro Seite.
2. **Textseiten** gehen in zusammenhängenden Blöcken an Docling (`page_range`), verteilt auf die Worker.
3. **Pixelseiten** werden in Vierergruppen gerendert und parallel vom VLM gelesen.
4. Beides läuft gleichzeitig. Seitenindex im Ergebnis = Index im Original.

| Klasse | Erkennung (Startwerte, mit Eval-Set zu kalibrieren) | Behandlung |
|---|---|---|
| `digital` | mindestens 20 sichtbare Zeichen, kein Zeichensalat | Docling, kein OCR, kein VLM |
| `mixed` | wie `digital`, dazu Rasterbild mit kürzerer Seite ≥ `EMBEDDED_IMAGE_MIN_PX` | Docling; jedes solche Bild liest das VLM, der Text steht an der Stelle des Bildes |
| `scanned` | weniger als 20 Zeichen Text | rendern, VLM |
| `scanned_with_ocr_layer` | ≥ 50 % der Textobjekte unsichtbar (Render-Mode 3) und ≥ 50 % der Seite Rasterbild | VLM; mit `TRUST_SCANNER_OCR_LAYER=true` Docling auf der OCR-Ebene |
| `garbled` | > 5 % Ersatz-/Private-Use-/nicht abbildbare Zeichen, oder > 40 % vokallose Wörter, oder < 50 % Buchstaben/Ziffern | rendern, VLM |
| `form` | ausgefüllte Formularfelder oder Freitext-Anmerkungen | rendern (mit Feldwerten), VLM |
| `empty` | keine Objekte | leere Seite, kein Aufruf |

## Entscheidungen und warum

- **Klassisches TableFormer statt TableFormerV2.** V2 käme ohne OpenCV aus und war schneller (4,2 s statt 5,6 s
  für 10 Seiten), hat aber auf einer einfachen Gittertabelle Zellen verloren und verdoppelt
  (`| Kalium | | | 5,4 mmol/l 3,5 – 5,1 |`). Das klassische Modell las dieselben Tabellen fehlerfrei.
  Folge: `opencv-python-headless` (Apache-2.0) ist Abhängigkeit. Das Wheel bündelt FFmpeg-Bibliotheken (LGPL),
  die nicht benutzt werden. Siehe „Offen".
- **Formulare gehen ans VLM**, obwohl sich Feldwerte in die Textebene einbrennen lassen (`FPDFPage_Flatten`).
  Im Test verlor Docling danach die Zuordnung (`Name:`, `Kalium:`, dann beide Werte) und meldete ein
  angekreuztes Kästchen als `- [ ]`. Das VLM lieferte `Name: FELDWERT Mustermann` und `Nüchtern: ☒`.
  Ohne VLM wird eingebrannt und mit `vlm_unavailable_form_from_text_layer` gewarnt.
- **Abdeckungsprüfung.** Für jede Docling-Seite wird die Zahl der Buchstaben und Ziffern mit der Textebene
  verglichen. Unter `PDF_MIN_TEXT_COVERAGE` (0,95) liest das VLM die Seite (`text_coverage_low_used_vlm`).
  Auf den Testdokumenten lag die Abdeckung bei genau 100 %.
- **Text in Grafiken.** Docling hängt Text innerhalb einer erkannten Grafik als Kinder an das Bild und gibt ihn
  nicht aus. Der Serializer gibt ihn jetzt mit aus (Achsenbeschriftungen eines Vektordiagramms).
- **Orientierung über das VLM.** Die Seite wird in vier Drehungen auf ein beschriftetes Blatt gesetzt, das Modell
  nennt das aufrechte Feld. Gemma 4: 12 von 12 richtig; die direkte Frage nach dem Winkel nur 8 von 12.
  Kosten: ein kurzer Aufruf pro Scanseite (ca. 570 Prompt-Tokens, 1 Ausgabe-Token). Gilt für Scanseiten in PDFs
  und für TIFF, nicht für Fotos (EXIF) und nicht für das Profil `deepseek-ocr-2`.
- **Gleiche Bilder nur einmal.** Ein Briefkopf-Bild, das auf jeder Seite steht, wird pro Request einmal gelesen.
- **Kacheln nur bei zu großen Bildern.** Ein breites, aber kleines Bild (900 × 300) wird nicht mehr zerschnitten.
- **Zeitbudget.** Nach `REQUEST_BUDGET_S` werden fertige Seiten geliefert, die übrigen mit
  `page_failed:budget_exceeded` markiert. Ist keine Seite fertig: HTTP 504.

## Messwerte

| Fall | nativ (macOS, 4 Worker) | Container (podman-VM) |
|---|---|---|
| digitales PDF, 10 Seiten, 20 Tabellen | 3,7 s | 16 s |
| digitales PDF, 1 Seite | – | 2,6 s |
| gescanntes PDF, 10 Seiten (Gemma lokal) | 30 s | – |
| 4 Scanseiten, um 0/90/180/270° gedreht | alle aufgerichtet, je 15 von 15 Zahlen/Einheiten | – |
| Klassifikation, 10 Seiten | 20 ms | – |

Der Container ist hier etwa fünfmal langsamer als nativ, unabhängig von Worker- und Thread-Zahl
(4×1: 16 s, 4×2: 22 s, 2×4: 21 s, 1×4: 27 s). Das liegt an Torch auf Linux/aarch64 in der VM und sagt wenig
über x86_64 aus. Das Ziel „10 Seiten digital unter 5 s" ist nativ erreicht, auf der Zielhardware offen.

## Offen

- Laufzeiten auf der Zielhardware. Falls CPU nicht reicht: Image-Variante mit CUDA-Torch und `DOCLING_DEVICE=cuda`.
- OpenCV: bleibt es bei der LGPL-Beigabe im Wheel, oder soll TableFormer ohne OpenCV betrieben werden
  (es wird nur `cv2.resize` benutzt)?
- `DESCRIBE_FIGURES` (Bildbeschreibungen) ist noch nicht umgesetzt.
- Seiten mit digitalem Text **über** einem ganzseitigen Scan gelten als `mixed`; das Bild wird ohne den
  darüberliegenden Text gelesen. Nicht an echten Dokumenten geprüft.
- Bilder auf Seiten mit `/Rotate` werden ans Seitenende gesetzt, wenn Docling dort kein Bild erkannt hat.
- Schwellen der Klassifikation sind Startwerte ohne Kalibrierung.
