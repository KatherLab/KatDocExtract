# Eval-Set, Metriken, Benchmark

Alles hier ist synthetisch. Namen, Daten und Werte stammen aus einem Generator mit festem
Startwert; echte Patientendaten haben in diesem Ordner nichts verloren.

## Ablauf

```bash
uv run python -m eval.generate                      # Korpus nach eval/corpus/ erzeugen
uv run python -m eval.run --name qwen4              # auswerten, Einstellungen aus der Umgebung bzw. .env
uv run python -m eval.run --name prod --url http://host:3001 --api-key …   # gegen einen laufenden Dienst
```

Ergebnis: `eval/out/<name>.md` (Report) und `eval/out/<name>.json`. Mit `--save-outputs` bleibt
zusätzlich das extrahierte Markdown der Korpus-Dokumente liegen, mit `--strict` endet der Lauf mit
Exit-Code 1, wenn eine Abnahmeschwelle verfehlt wird. Ohne `--url` läuft der Dienst im selben
Prozess; nur dann werden die VLM-Aufrufe pro Dokument gezählt.

Die Dokumente selbst werden nicht eingecheckt, sie entstehen bei jedem Aufruf identisch neu.
Eingecheckt sind Generator, Ground Truth (`*.gt.md`) und `manifest.json`, damit Änderungen an der
Wahrheit im Review sichtbar sind. Die Legacy-Formate (DOC, XLS, PPT, RTF, ODT) entstehen per
LibreOffice und fehlen, wenn es nicht installiert ist (im Container ist es vorhanden).

## Zwei Konfigurationen vergleichen

```bash
uv run python -m eval.compare --a qwen4 VLM_MODEL=qwen4 VLM_PROFILE=qwen4 \
                              --b deepseek VLM_MODEL=deepseek-ocr-2 VLM_PROFILE=deepseek-ocr-2
uv run python -m eval.compare --a dpi150 RENDER_DPI=150 --b dpi200 RENDER_DPI=200 --only scan
uv run python -m eval.compare --a ocr-aus TRUST_SCANNER_OCR_LAYER=false --b ocr-an TRUST_SCANNER_OCR_LAYER=true
uv run python -m eval.compare --a qwen4 --b deepseek      # zwei vorhandene Reports, ohne neuen Lauf
```

Jede Seite ist ein Reportname, gefolgt von Umgebungsvariablen. Der Vergleich landet in
`eval/out/compare-<a>-<b>.md`.

## Metriken

Beide Seiten werden gleich normalisiert: Markdown- und HTML-Syntax sowie Leerraum zählen nicht,
Zeichen zählen. `5.4` ist nicht `5,4`, `–` ist nicht `-`.

| Metrik | Bedeutung |
|---|---|
| CER, WER | Edit-Distanz auf Zeichen bzw. Wörtern, geteilt durch die Länge der Ground Truth |
| Zahlentreue | Anteil der Zahlen-Tokens der Ground Truth, die exakt vorkommen. Vergleichszeichen (`<`, `≤`, `±`) und eine direkt folgende Einheit gehören zum Token: `5,4 mmol/l`, `< 0,5 mg/dl`, `153/73 mmHg`, `04.04.2026` |
| Tabellen-F1 | F1 über Zellen. Eine Zelle zählt, wenn Text, Spalte und Zeile (erste Zelle der Zeile) stimmen. Ein Wert in der falschen Spalte oder Zeile ist ein Fehler |
| Reihenfolge | Anteil der Absätze der Ground Truth, die in der Ausgabe in richtiger Reihenfolge vorkommen |
| Fremdwörter | Anteil der Wörter der Ausgabe, die in der Ground Truth nirgends vorkommen (Halluzinationen, Lesefehler) |
| Latenz, VLM-Aufrufe | pro Dokument; p50 und p95 pro Kategorie |

Abnahmeschwellen stehen in `eval/run.py` (`THRESHOLDS`) und entsprechen dem Auftrag. Sie werden
nicht angepasst, wenn ein Modell sie verfehlt; der Report nennt die scheiternden Dokumente.

## Eigene Dokumente: `EVAL_EXTRA_DIR`

```bash
EVAL_EXTRA_DIR=/pfad/zu/dokumenten uv run python -m eval.run --name intern
```

Alle Dateien des Ordners werden mit ausgewertet. Liegt neben `befund.pdf` eine `befund.pdf.gt.md`
(oder `befund.gt.md`), wird gegen sie gemessen, sonst zählen nur Status, Latenz und Warnungen.
Von diesen Dokumenten gelangen ausschließlich Zahlen in Report und JSON: Sie heißen dort
`extra-001`, `extra-002`, …; Dateinamen und Text werden weder geloggt noch gespeichert, auch nicht
mit `--save-outputs`. Der Dienst bekommt als Dateinamen nur `document.<endung>` zu sehen.

Der Ordner gehört nicht ins Repository. Bei echten Dokumenten muss auch der VLM-Endpoint dafür
zugelassen sein, und `eval/out/` bleibt trotzdem besser auf dem Rechner, auf dem gemessen wurde.

## Benchmark und Lasttest

```bash
uv run python -m eval.bench --runs 5 --with-100                        # gegen die Performance-Ziele
uv run python -m eval.loadtest --url http://host:3001 --api-key … --users 8 --duration 120
```

Die Ziele gelten für 8 vCPUs mit dem Sprachmodell auf eigener Hardware. Zahlen von einem Laptop
oder aus einer VM sind nur ein Anhaltspunkt. Der Lasttest schickt den gemischten Korpus mit
mehreren gleichzeitigen Nutzern; `429` unter Überlast ist gewollt und wird getrennt gezählt.
