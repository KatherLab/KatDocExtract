# VLM-Anbindung (Meilenstein 3)

Stand: 2026-12-14. Geprüft gegen llama.cpp mit `ggml-org/gemma-4-26B-A4B-it-GGUF:Q4_0` (lokal, Apple M5 Pro).
Qwen4 über LiteLLM/vLLM ist **nicht** geprüft; das steht für die Zielumgebung aus.

## Aufbau

- `vlm/client.py`: einziger Ort mit ausgehenden Verbindungen. Schlanker HTTP-Client statt OpenAI-SDK, damit
  Statusklassen, Retries und Token-Zählung unter eigener Kontrolle bleiben und nichts mitloggt.
- `vlm/profiles.py` + `profiles/*.yaml`: alles Modellspezifische (Prompt, Extras, Tag-Entfernung).
- `vlm/output.py`: Ausgabeprüfung. `vlm/ocr.py`: Ablauf pro Bild (Kacheln, Wiederholung, Markierung).
- `imaging.py`: Laden (TIFF mehrseitig, HEIC, GIF erster Frame), EXIF-Drehung, Skalierung, Kacheln.

## Verhalten

| Fall | Reaktion | Warnung |
|---|---|---|
| Wiederholungsschleife | einmal als zwei überlappende Hälften neu; bleibt sie, nach der ersten Wiederholung abschneiden + `[OCR unvollständig]` | `retried_as_tiles` bzw. `repetition_loop` |
| Abbruch an `max_tokens` | `[OCR unvollständig]` anhängen | `truncated` |
| Leere Antwort bei nicht-leerem Bild | ein weiterer Versuch | `empty_output`, wenn weiter leer |
| Modell meldet `[KEIN TEXT]` | leere Seite, kein weiterer Versuch | – |
| Leerseite (unter 12 abweichende Pixel) | kein VLM-Aufruf | – |
| 429 / 5xx / Timeout | bis zu 2 Wiederholungen mit Backoff | – |
| Seite scheitert endgültig | `[Seite konnte nicht verarbeitet werden]`, Dokument wird trotzdem geliefert | `page_failed:<grund>` |
| Alle Seiten scheitern | HTTP 500 | – |
| Eingebettetes Bild scheitert | `[Bild: Text nicht transkribiert]` an der Stelle | `embedded_image_failed:<grund>` |
| Kein VLM konfiguriert | Bilder: HTTP 503; Office: Marker wie oben | `embedded_image_not_transcribed` |

Die Schleifenerkennung hat bewusst hohe Schwellen (8 gleiche Zeilen mit Inhalt, 40 gleiche Zeilen ohne
Buchstaben/Ziffern), weil Formulare und Tabellen legitim Zeilen wiederholen. Bei Abbruch an `max_tokens`
halbieren sich die Schwellen.

## Beobachtungen mit Gemma 4

- `reasoning_effort: "none"` wird angenommen; `usage` meldet keine Reasoning-Tokens.
- Synthetischer Arztbrief (A4, 200 dpi) sauber und als verrauschter, 2° schräger JPEG-Scan: jeweils 19 von 19
  geprüften Zahlen und Einheiten exakt, Umlaute und Tabelle korrekt. Rund 5,5 s pro Seite (lokal, ein Slot).
- Ohne ausdrückliche Regel schrieb das Modell Sonderzeichen als LaTeX (`$\mu$mol/l`, `$\ge$`). Regel 9 im
  Prompt behebt das. Zahlentreue-Metriken müssen so etwas erkennen (Meilenstein 6).
- Auf einer Leerseite antwortete das Modell mit einem Satz statt mit nichts. Deshalb: Leerseiten ohne VLM
  erkennen und im Prompt ein festes `[KEIN TEXT]` verlangen.
- Das Modell fasst umbrochene Zeilen eines Absatzes zusammen. Das ist für Fließtext erwünscht.
- Die Stichprobe ist klein (ein Layout, ein Font). Belastbare Aussagen liefert erst das Eval-Set.

## Offen

- LiteLLM: reicht es `reasoning_effort="none"` unverändert an vLLM durch, und antwortet Qwen4 dann ohne Reasoning?
  `katdoc`-seitig fällt ein Fehler auf: Log-Warnung `vlm_reasoning_tokens`, Zähler `tokens["reasoning"]`.
- Orientierungserkennung: seit Meilenstein 4 für Scanseiten in PDFs und für TIFF (siehe `pdf-notes.md`).
  Fotos werden nur nach EXIF gedreht.
- Bildbeschreibungen (`DESCRIBE_FIGURES`) gibt es noch nicht.
