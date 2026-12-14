# KatDocExtract

Wandelt Dokumente in Markdown um, über eine API, die mit der OCR-API von Mistral kompatibel ist.
Gebaut für [LibreChat](https://www.librechat.ai/) im klinischen Umfeld: Was im Dokument steht,
kommt unverändert im Sprachmodell an, und nichts davon bleibt auf dem Server liegen.

- **Treue vor allem.** Nichts wird erfunden, korrigiert, zusammengefasst oder ausgelassen. Was
  nicht lesbar ist, wird als `[unleserlich]` markiert. Jeder Rückfall auf einen schwächeren Weg
  steht als Warnung in der Antwort und in den Metriken.
- **Sprachmodell nur, wo Pixel gelesen werden müssen.** Office-Dateien und digitale PDFs werden
  über ihre Textstruktur gelesen ([Docling](https://github.com/docling-project/docling)), Scans,
  Fotos und eingebettete Bilder über ein Vision-Modell.
- **Datenschutz.** Dokumente liegen nur im Arbeitsspeicher. Geloggt werden Metadaten, nie Inhalt
  und nie Dateinamen. Die einzige ausgehende Verbindung führt zum konfigurierten Modell.
- **Modellunabhängig.** Jedes Vision-Modell hinter einer OpenAI-kompatiblen Chat-Completions-API;
  Eigenheiten stecken in einem YAML-Profil, nicht im Code.

Version 2 ist ein Neubau. Wer von Version 1 kommt: [Migration](#migration-von-version-1).

## Schnellstart

```bash
cp .env.example .env
# mindestens setzen: API_KEYS, SIGNING_SECRET, VLM_BASE_URL, VLM_MODEL
docker compose up -d --build
curl -s localhost:3001/ready
```

```bash
curl -s localhost:3001/v1/ocr \
  -H "Authorization: Bearer $API_KEY" -H "Content-Type: application/json" \
  -d "{\"document\": {\"type\": \"document_url\", \"document_url\": \"data:application/pdf;base64,$(base64 < befund.pdf | tr -d '\n')\"}}"
```

Ohne API-Keys startet der Dienst nicht (`ALLOW_NO_AUTH=true` nur für lokale Entwicklung). Ohne
Vision-Modell laufen alle Formate mit Textstruktur; Scans und Fotos werden mit `503` abgelehnt.

Das Image enthält die Docling-Modelle und LibreOffice und läuft ohne Internet, als Nicht-Root, mit
schreibgeschütztem Dateisystem und ohne Capabilities (siehe `compose.yml`).

## Einbindung in LibreChat

`librechat.yaml`:

```yaml
ocr:
  strategy: "mistral_ocr"
  apiKey: "${OCR_API_KEY}"          # einer der API_KEYS von KatDocExtract
  baseURL: "${OCR_BASEURL}"         # z. B. http://katdocextract:3001/v1
  mistralModel: "katdocextract"     # wird nicht ausgewertet
```

LibreChat lädt die Datei hoch (`POST /files`), holt eine signierte Adresse, schickt diese an
`POST /ocr` und löscht die Datei wieder. KatDocExtract ruft die Adresse dabei **nicht** per HTTP
ab, sondern erkennt die eigene Signatur und liest die Datei aus dem Speicher. Fremde Adressen
werden mit `400` abgelehnt; es gibt keinen URL-Abruf.

Jede Seite der Antwort trägt zusätzlich `x_extraction` (Methode, Dauer, Warnungen). LibreChat
liest nur `pages[].markdown` und ignoriert das Feld. Falls ein anderer Client daran scheitert:
`EXTENDED_RESPONSE=false`.

### Hinter einem Reverse Proxy unter einem Pfad

Der Dienst kann unter einem Pfad auf einer bestehenden Domain liegen, etwa neben LiteLLM. Einen
eigenen Pfad braucht er dort in jedem Fall, weil LiteLLM selbst `/v1/files`, `/v1/ocr` und
`/health` belegt.

```
PUBLIC_BASE_URL=https://ai.example.org/katdoc      # .env von KatDocExtract
baseURL: "https://ai.example.org/katdoc/v1"        # librechat.yaml
```

Ein Caddy-Beispiel liegt in [`deploy/caddy/Caddyfile.example`](deploy/caddy/Caddyfile.example). Der
Proxy darf den Pfad entfernen oder stehen lassen, beides funktioniert. Zu beachten: Anfragen
werden bis rund 70 MB groß (50 MB Datei als Base64), und Antworten dürfen bis zu 270 s brauchen.
Der Metrik-Port wird nicht über den Proxy veröffentlicht.

## Formate

| Eingabe | Weg | Sprachmodell |
|---|---|---|
| DOCX, PPTX, XLSX, ODT, ODS, ODP, HTML, EPUB | Docling, direkt aus der Dateistruktur | nur für eingebettete Bilder |
| DOC, XLS, PPT, RTF | LibreOffice (eigener Prozess, ohne Makros) wandelt um, dann Docling | nur für eingebettete Bilder |
| PDF mit Textebene | Docling pro Seite, Tabellen mit TableFormer | nur für eingebettete Bilder |
| PDF gescannt, Seite mit kaputter Textebene, ausgefülltes Formular | Seite wird gerendert und gelesen | ja |
| PNG, JPEG, TIFF (mehrseitig), HEIC, WebP, BMP, GIF | wird gelesen | ja |
| E-Mail (EML, MSG) | Kopf, Text und Anhänge, Anhänge rekursiv | je nach Anhang |
| Text, Markdown, CSV, JSON, XML | unverändert bzw. als Tabelle | nein |
| ZIP | nur mit `ALLOW_ZIP=true` | je nach Inhalt |

Der Dateityp wird an den ersten Bytes erkannt, nie an Endung oder Mimetype. Jede PDF-Seite wird
einzeln eingestuft; ein Dokument aus digitalen Seiten und Scans nimmt pro Seite den passenden Weg.
Scans werden vor dem Lesen aufgerichtet. Einzelheiten: [`docs/pdf-notes.md`](docs/pdf-notes.md),
[`docs/formats-notes.md`](docs/formats-notes.md), [`docs/vlm-notes.md`](docs/vlm-notes.md).

## API

Alle Routen gibt es mit und ohne `/v1`. Anmeldung mit `Authorization: Bearer <key>`.

| Route | Zweck |
|---|---|
| `POST /v1/ocr` | Dokument umwandeln. `document` ist eine Base64-`data:`-URL, eine `file_id` oder eine von diesem Dienst signierte Adresse. `pages` wählt Seiten aus (ab 0). |
| `POST /v1/files` | Datei hochladen (multipart). Bleibt höchstens `FILE_TTL_S` im Arbeitsspeicher. |
| `GET /v1/files/{id}/url` | signierte Adresse für die Datei |
| `DELETE /v1/files/{id}` | sofort löschen |
| `GET /health`, `GET /ready` | Lebenszeichen; Bereitschaft von Workern, LibreOffice und Modell |

Antwort von `/v1/ocr`:

```json
{
  "model": "qwen4",
  "pages": [
    {
      "index": 0,
      "markdown": "# Arztbrief\n\n…",
      "images": [],
      "dimensions": null,
      "x_extraction": {"method": "docling", "duration_ms": 412, "warnings": []}
    }
  ],
  "usage_info": {"pages_processed": 1, "doc_size_bytes": 48211}
}
```

`method` ist `docling`, `vlm`, `mixed`, `passthrough` oder `none`. Fehler haben die Form
`{"detail": "…", "error": {"code": "…", "message": "…"}}` und enthalten nie Dokumentinhalt.

| Status | Bedeutung |
|---|---|
| 400 | ungültige Anfrage; fremde Adresse (`bad_url`) |
| 401 | API-Key fehlt oder ist falsch |
| 413 | Datei, Bild oder Anfrage zu groß |
| 415 | Dateityp wird nicht unterstützt |
| 422 | Dokument verschlüsselt, beschädigt, leer oder mit zu vielen Seiten |
| 429 | überlastet, mit `Retry-After` |
| 503 | Dokument braucht das Sprachmodell, das nicht erreichbar ist |
| 504 | Zeitbudget (`REQUEST_BUDGET_S`) überschritten |

Mit `ENABLE_UI=true` gibt es unter `/ui` eine kleine Testseite (Datei wählen, Markdown ansehen).
Sie nutzt die normale API mit einem eingetippten API-Key und speichert nichts.

## Konfiguration

Alles über Umgebungsvariablen; [`.env.example`](.env.example) beschreibt jede einzelne. Die wichtigsten:

| Variable | Standard | Bedeutung |
|---|---|---|
| `API_KEYS` / `API_KEYS_FILE` | – | erlaubte Keys, durch Komma getrennt bzw. einer pro Zeile |
| `SIGNING_SECRET` | zufällig pro Start | Schlüssel für signierte Adressen; setzen, damit sie einen Neustart überleben |
| `VLM_BASE_URL`, `VLM_MODEL`, `VLM_API_KEY` | – | OpenAI-kompatibler Endpoint des Vision-Modells |
| `VLM_PROFILE` | `default` | Profil aus `src/katdocextract/profiles/` (Prompts, Bildgröße, Eigenheiten) |
| `VLM_REASONING_EFFORT` | `none` | wird mitgeschickt; leer lassen, wenn das Modell den Parameter nicht kennt |
| `VLM_CONCURRENCY` | 8 | gleichzeitige Anfragen an das Modell, über alle Dokumente |
| `DOCLING_WORKERS` | 4 | Worker-Prozesse für Docling und PDF-Rendering |
| `RENDER_DPI` | 200 | Auflösung für Scans; 150 kostet messbar Zahlentreue |
| `TRUST_SCANNER_OCR_LAYER` | `false` | unsichtbare OCR-Ebene eines Scanners übernehmen statt neu lesen |
| `REQUEST_BUDGET_S` | 270 | Zeitbudget pro Dokument; LibreChat bricht nach 300 s ab |
| `MAX_FILE_MB`, `MAX_PAGES` | 50, 300 | Eingabegrenzen |
| `PUBLIC_BASE_URL` | – | externe Adresse hinter einem Proxy mit Pfad |
| `METRICS_PORT` | 9464 | Prometheus-Metriken; 0 schaltet sie ab |

Ein schnelles Modell nutzt man über `VLM_CONCURRENCY` aus: so hoch, wie der Modellserver parallel
verarbeitet. `VLM_REQUEST_CONCURRENCY` begrenzt, wie viel davon ein einzelnes Dokument belegen darf.

## Datenschutz und Sicherheit

- Uploads und Arbeitsdateien liegen im Arbeitsspeicher bzw. auf `tmpfs` und werden nach der
  Anfrage, per `DELETE` oder nach Ablauf der Frist gelöscht. Es gibt keinen Ergebnis-Cache.
- Logs sind JSON und enthalten nur Metadaten: Request-ID, Hash-Präfix, Typ, Seitenzahl, Methode,
  Dauer, Fehlerklasse. Einen Modus, der Inhalte loggt, gibt es nicht.
- Keine ausgehenden Verbindungen außer zum Vision-Modell. Kein URL-Abruf. Hugging Face ist im
  Container offline geschaltet, die Modelle liegen im Image.
- LibreOffice läuft pro Umwandlung als eigener Prozess mit frischem Profil und abgeschalteten Makros.
- Grenzen für Dateigröße, Seitenzahl, Bildpixel und ZIP-Inhalte.
- Nur permissiv lizenzierte Abhängigkeiten ([`LICENSES.md`](LICENSES.md)); `scripts/check_licenses.py`
  lässt den Build bei GPL/AGPL scheitern. Kein PyMuPDF.

## Betrieb

Metriken (`katdoc_*`) stehen auf Port 9464 unter `/metrics`, ohne API-Key: nur intern erreichbar
machen. Die Labels stammen aus festen Wertemengen; Dateinamen, Hashes, Request-IDs, Nutzer und
Keys kommen darin nicht vor.

- [`deploy/prometheus/alerts.yml`](deploy/prometheus/alerts.yml): Alarme für Ausfall, Fehleranteil,
  Modellfehler, Warteschlangen, Zeitüberschreitungen, Qualitäts-Rückfälle und versehentlich
  aktiviertes Reasoning
- [`deploy/grafana/katdocextract.json`](deploy/grafana/katdocextract.json): Dashboard zum Importieren

Speicherbedarf: mit vier Workern wurden im Container rund 4 GB gemessen; mit Dokumenten in
Arbeit 6 bis 8 GB einplanen. Der Dienst läuft bewusst als ein Prozess (der
Dateispeicher liegt im RAM); skaliert wird über `DOCLING_WORKERS` und `VLM_CONCURRENCY`.

## Qualität messen

`eval/` enthält einen synthetischen Korpus mit Ground Truth, Metriken (CER, WER, Zahlentreue,
Tabellen, Lesereihenfolge, Halluzinationen), einen Vergleich zweier Konfigurationen, Benchmark und
Lasttest. Bedienung: [`eval/README.md`](eval/README.md), bisherige Ergebnisse:
[`docs/eval-notes.md`](docs/eval-notes.md).

```bash
uv run python -m eval.generate && uv run python -m eval.run --name qwen4
```

Vor dem Produktivbetrieb mit dem endgültigen Modell laufen lassen, am besten zusätzlich mit eigenen
Dokumenten über `EVAL_EXTRA_DIR`.

## Migration von Version 1

Version 1 schickte jede Seite an DeepSeek-OCR. Version 2 ist ein Neubau mit anderer
Konfiguration; die alte `.env` passt nicht mehr.

| Version 1 | Version 2 |
|---|---|
| `VLLM_BASE_URL`, `VLLM_API_KEY`, `VLLM_MODEL` | `VLM_BASE_URL`, `VLM_API_KEY`, `VLM_MODEL`; für DeepSeek-OCR-2 zusätzlich `VLM_PROFILE=deepseek-ocr-2` |
| `CONCURRENT_REQUEST_LIMIT` | `VLM_CONCURRENCY` |
| `FILES_DIR` (Dateien auf Platte) | entfällt; Dateien liegen nur im RAM (`FILE_TTL_S`, `FILESTORE_MAX_MB`). Das alte Verzeichnis kann gelöscht werden. |
| `PDF_TEXT_RENDER_DPI` | `RENDER_DPI` |
| `MIN_TEXT_DENSITY`, `MAX_MOJIBAKE_RATIO` | entfallen; die Seiteneinstufung ist fest eingebaut |
| `MARKDOWN_PAGE_BREAKS` | entfällt; jede Seite ist ein eigener Eintrag in `pages` |
| kein API-Key nötig | `API_KEYS` ist Pflicht; denselben Key in LibreChat als `OCR_API_KEY` eintragen |
| `document_url` mit beliebiger `https://`-Adresse | wird mit `400` abgelehnt; nur `data:`-URL, `file_id` oder eigene signierte Adresse |
| Anfragefelder `pdf_mode`, `inline_figure_text` | werden ignoriert; der Weg wird pro Seite automatisch gewählt |
| Bilder als `images[].image_base64` | `images` ist immer leer; Text in Bildern steht an Ort und Stelle im Markdown |
| Web-Oberfläche unter `/` | Testseite unter `/ui`, nur mit `ENABLE_UI=true` |
| PyMuPDF (AGPL) | pypdfium2 und Docling |

Für LibreChat ändert sich außer dem API-Key nichts: gleiche `strategy`, gleiche Routen.

## Entwicklung

```bash
uv sync
uv run python scripts/download_models.py models     # Docling-Modelle, einmalig
uv run pytest -q
uv run ruff check . && uv run mypy
docker build --target test -t katdoc-test . && docker run --rm katdoc-test   # mit LibreOffice
```

Python ≥ 3.12. Docling ist exakt gepinnt; ein Update braucht einen Durchlauf des Eval-Sets.
Aufbau und Entscheidungen stehen in `docs/`.

## Offene Punkte

- Mit Qwen4 hinter LiteLLM noch nicht gemessen: Qualität, Laufzeiten, und ob LiteLLM
  `reasoning_effort` an vLLM durchreicht. Der Alarm `KatDocVlmReasoningEnabled` zeigt es an.
- Die Schwellen der Seiteneinstufung sind nur an synthetischen Dokumenten geprüft.
- Open WebUI kann eine Mistral-kompatible OCR als Extraktions-Engine nutzen; ob es mit einer
  eigenen Basis-URL gegen diesen Dienst funktioniert, ist nicht getestet.
- MSG-Dateien sind nur mit erzeugten Testdaten geprüft.
