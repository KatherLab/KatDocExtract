# Eval-Ergebnisse (Meilenstein 6)

Bedienung des Eval-Sets: [`eval/README.md`](../eval/README.md). Diese Notiz hält fest, was gemessen
wurde, womit, und was davon noch nichts über den Zielbetrieb aussagt.

## Womit gemessen wurde

- Modell: Gemma 4 26B (GGUF Q4_0) über llama.cpp auf einem MacBook (M5 Pro), Profil `gemma4`.
  Qwen4 und DeepSeek-OCR-2 standen lokal nicht zur Verfügung. **Der Vergleich Qwen4 gegen
  DeepSeek-OCR-2 ist vorbereitet, aber nicht gelaufen** (Befehl in `eval/README.md`).
- Dienst: nativ auf dem Mac, 4 Docling-Worker, `RENDER_DPI=200`. Legacy-Formate im Container
  (podman-VM), weil LibreOffice nur dort installiert ist.
- Korpus: 30 synthetische Dokumente, davon 5 Fehlerfälle. Stand 14.12.2026.

## Qualität gegen die Abnahmeschwellen

| Kategorie | Dokumente | CER | Zahlentreue | Schwelle | Ergebnis |
|---|---|---|---|---|---|
| Digital und Office (DOCX, PDF ein- und zweispaltig, Tabelle über Seitenumbruch, XLSX, PPTX, EML, falsche Endung) | 9 | 0,00 % | 100 % (0 von 787 Zahlen fehlen) | CER < 0,5 %, 100 %, kein VLM | bestanden |
| Legacy (DOC, RTF, ODT, XLS, PPT), im Container | 5 | 0,00 % | 100 % | wie oben | bestanden |
| Saubere Scans, 300 dpi | 2 (3 Seiten) | 0,00 % | 100 % | CER < 2 %, ≥ 99,5 % | bestanden |
| Verrauschte Scans, 200 dpi, 1–3° schräg, JPEG 55 | 3 (4 Seiten) | 0,00 % | 100 % | CER < 5 %, ≥ 98 % | bestanden |

VLM-Aufrufe bei digitalen Dokumenten: null, außer beim DOCX mit eingebettetem Scan (ein Aufruf für
das Bild, fehlerfrei gelesen). Scans brauchen zwei Aufrufe pro Seite: Ausrichtung und Transkription.

Sonderfälle ohne Schwelle im Auftrag:

| Dokument | Ergebnis |
|---|---|
| Formular-Scan (Checkboxen, Stempel, Kürzel in Handschrift-Font) | CER 0,00 %; Checkboxen, Stempel und Kürzel korrekt. In einem früheren Lauf wurde `I1` in Schreibmaschinenschrift einmal als `II` gelesen |
| Gemischtes PDF (digital, Scan-Seite, Seite mit Screenshot) | CER 0,00 %, erst nach der Korrektur unten |
| Foto (Perspektive, Schatten), HEIC, zweiseitiges TIFF | CER 0,00 % |
| Sehr schlechter Scan (120 dpi, 3° schräg, doppelt verrauscht, JPEG 25; härter als verlangt) | CER 0,76 %, Zahlentreue 100 %. Fehler: `·` und `–` werden zu `-`, einmal `rn` zu `m` |
| Fehlerfälle (verschlüsselt, beschädigt, 0 Byte, Pixelbombe, unbekannter Typ) | 422, 422, 422, 413, 415 wie erwartet |

Einordnung: Der Korpus ist sauber gesetzter Text in einer Schrift. Null Fehler heißt hier, dass die
Pipeline nichts verliert oder umstellt, nicht dass echte Klinik-Scans fehlerfrei gelesen würden.
Dafür ist `EVAL_EXTRA_DIR` da.

## Was der Eval gefunden hat

1. **Breite Screenshots wurden stillschweigend verworfen.** Eingebettete Bilder zählten nur, wenn
   die kürzere Seite mindestens 300 px hatte. Ein Screenshot mit fünf Laborzeilen (750 × 262 px)
   fiel durch, ohne Warnung. Jetzt entscheidet die Pixelzahl (`EMBEDDED_IMAGE_MIN_PX`² Pixel und
   kürzere Seite ab einem Drittel davon); Logos (400 × 100) und Linien bleiben draußen. Folge:
   Ein großes Banner-Logo kostet nun einen VLM-Aufruf pro Anfrage.
2. **Verbundene Titelzeile in Excel.** Eine über die Tabelle verbundene Titelzelle erscheint als
   eigener Absatz vor der Tabelle statt als verbundene Tabellenzeile. Inhalt vollständig,
   Tabellen-F1 dort 99 %. Nicht geändert.
3. Drei Fehler lagen im Eval-Set selbst (abgeschnittenes Scan-Bild, Tabellenkopf bei
   Spaltenumbruch, wiederholte Kopfzeilen in der Reihenfolge-Metrik) und sind behoben.

## Konfigurationsvergleiche

**Render-Auflösung 150 gegen 200 dpi** (nur Scans):

| | 150 dpi | 200 dpi |
|---|---|---|
| Saubere Scans: CER / Zahlentreue | 0,46 % / 98,85 % (2 von 117 Zahlen in der langen Labortabelle falsch) | 0,00 % / 100 % |
| Verrauschte Scans: CER | 0,02 % | 0,00 % |
| Sehr schlechter Scan: CER / Tabellen-F1 | 1,10 % / 84,7 % | 0,76 % / 94,7 % |
| Zeit | kein Vorteil messbar | |

150 dpi verfehlt die Schwelle für saubere Scans und spart mit diesem Modell keine Zeit.
`RENDER_DPI=200` bleibt Standard.

**Unsichtbare OCR-Ebene des Scanners vertrauen** (Scan mit absichtlich schlechter OCR-Ebene):

| | ignorieren (Standard) | vertrauen |
|---|---|---|
| CER | 0,00 % | 27,99 % |
| Zahlentreue | 100 % | 33,3 % (38 Zahlen falsch) |
| Zeit | 3,1 s | 1,5 s |

Der Fall ist so gebaut, dass die Ebene schlecht ist; er zeigt die Fallhöhe, nicht die typische
Qualität von Scanner-OCR. `TRUST_SCANNER_OCR_LAYER=false` bleibt Standard.

## Klassifikationsschwellen

Der Report weist pro Seite aus, worauf die Einstufung beruht (sichtbare Zeichen, Bildanteil der
Seite, Anteil unsichtbaren Texts). Alle 17 PDF-Seiten des Korpus wurden richtig eingestuft.

Kalibriert ist damit nur die Größenregel für eingebettete Bilder (siehe oben). Die übrigen
Schwellen (`MIN_TEXT_CHARS = 20`, Bildanteil und unsichtbarer Text je 50 %, Erkennung kaputter
Textebenen) lassen sich mit synthetischen Dokumenten nicht eichen: Die Merkmale liegen hier bei 0
oder 100 %, die Schwellen dazwischen werden nie berührt. Dafür braucht es echte Dokumente über
`EVAL_EXTRA_DIR`; der Report zeigt dann dieselben Zahlen, ohne Namen und Inhalt.

## Performance

Ziele gelten für 8 vCPUs und ein Sprachmodell auf eigener Hardware. Gemessen auf dem Mac mit
lokalem llama.cpp, das Anfragen praktisch nacheinander abarbeitet:

| Fall | p50 | p95 | Ziel p50 / p95 | |
|---|---|---|---|---|
| DOCX, 5 Seiten | 0,04 s | 0,04 s | 1,5 s / 3 s | erfüllt |
| Digitales PDF, 10 Seiten | 4,75 s | 4,82 s | 5 s / 10 s | erfüllt, knapp |
| Gescanntes PDF, 10 Seiten | 56,8 s | 84,1 s | 20 s / 40 s | **nicht erfüllt** |
| Foto | 1,9 s | 2,0 s | 5 s / 10 s | erfüllt |
| Gescanntes PDF, 100 Seiten | nicht gemessen | | 300 s | **offen** |

Der Scan-Fall hängt allein am Durchsatz des Modells: 20 Aufrufe für 10 Seiten, je rund 3 bis 5 s,
lokal ohne echte Parallelität. Ob die Ziele auf der H200 mit vLLM erreicht werden, ist ungemessen.
Zum Nachmessen dort: `python -m eval.bench --url … --runs 10 --with-100`. Falls es nicht reicht,
in dieser Reihenfolge: `VLM_CONCURRENCY` an vLLM anpassen, die Ausrichtungserkennung für Scans
abschalten (`ORIENTATION_DETECTION=false` halbiert die Aufrufe, gedrehte Seiten werden dann nicht
mehr aufgerichtet), erst zuletzt die Auflösung senken (kostet nachweislich Zahlentreue).

Das digitale PDF liegt im Container der podman-VM bei rund 16 s für 10 Seiten (Meilenstein 4);
die Ursache ist nicht geklärt und auf der Zielhardware zu prüfen.

**Lasttest** (6 gleichzeitige Nutzer, 112 s, gemischter Korpus, lokal): 21 Anfragen, alle 200,
keine Verbindungsfehler. Digitale Dokumente blieben bei p50 unter 0,1 s und p95 2,6 s, auch
während Scans das Modell belegten; Scans stauten sich am Modell (bis 111 s). Die Stichprobe ist
klein, 429 wurde nicht ausgelöst.
