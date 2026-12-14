# Weitere Formate und Fehlerfälle (Meilenstein 5)

Stand: 2026-12-14.

## Formate

| Format | Weg | Seitenmodell |
|---|---|---|
| HTML | Docling (HTML-Backend), ohne Nachladen von Bildern oder Dateien | eine Seite |
| EPUB | Docling, Kapitel in Spine-Reihenfolge | eine Seite |
| CSV | eigene Umsetzung (`pipeline/tabular.py`): Trennzeichen erkennen, Zellen unverändert | eine Seite |
| EML | Standardbibliothek `email` | eine Seite inkl. Anhänge |
| MSG | `python-oxmsg` (MIT) | eine Seite inkl. Anhänge |
| ZIP | nur mit `ALLOW_ZIP=true`, sonst HTTP 415 | eine Seite, Abschnitt je Datei |

- **HTML:** Skripte und Styles fallen weg. Das `<title>`-Element wird nicht als Überschrift ausgegeben (es
  verdoppelte sonst die `<h1>`). `<header>`/`<footer>` bleiben an ihrer Stelle. Externe Bilder werden weder
  geladen noch verlinkt; der Alt-Text bleibt.
- **CSV:** Trennzeichen `,` `;` Tab `|`. Zahlen und Daten bleiben Zeichen für Zeichen wie in der Datei.
  `|` in Zellen wird maskiert, Zeilenumbrüche werden `<br>`. Limit wie bei XLSX (`MAX_SHEET_CELLS`), mit Hinweis
  und Warnung `table_truncated`.
- **E-Mail:** Kopf (`Von`, `An`, `Cc`, `Datum`, `Betreff`), dann Text, dann je Anhang `## Anhang: <Dateiname>`.
  Der Typ jedes Anhangs wird an den Magic Bytes erkannt, nicht am MIME-Typ des Absenders.
  - Text: der `text/plain`-Teil. Hat er weniger als halb so viele Zeichen wie der HTML-Teil (Platzhalter wie
    „Ihr Programm zeigt kein HTML"), wird der HTML-Teil konvertiert.
  - Inline-Bilder unter `EMBEDDED_IMAGE_MIN_PX` (Signatur-Logos, Zählpixel) werden übersprungen. Größere und alle
    echten Bildanhänge liest das VLM.
  - Angehängte Nachrichten (`message/rfc822`) werden wie E-Mails behandelt, bis `ATTACHMENT_MAX_DEPTH` (2).
  - Höchstens `MAX_ATTACHMENTS` (50) Anhänge; der Rest wird gezählt und gemeldet.
- **ZIP:** Dateien in Archivreihenfolge als `## Datei: <Pfad>`. Abgelehnt mit 413 bei mehr als `ZIP_MAX_ENTRIES`
  Dateien, mehr als `ZIP_MAX_TOTAL_MB` entpackt oder Kompressionsrate über `ZIP_MAX_RATIO`. Beim Lesen wird
  mitgezählt; die Größenangabe im Archiv wird nicht geglaubt. `__MACOSX/` und `.DS_Store` werden ignoriert.
- **Bildbeschreibungen** (`DESCRIBE_FIGURES=true`, Standard aus): Liefert die Transkription eines Bildes keinen
  Text, folgt ein zweiter Aufruf, Ergebnis `> **Abbildung:** …`. Gilt für Bilddateien, Bildanhänge und eingebettete
  Rasterbilder; nicht für Vektorgrafiken in PDFs. Beschreibungen sind Interpretation: Im Test nannte Gemma 4 vier
  Balken mit den Höhen 120/300/200/420 „ansteigend".

## Teilfehler in Anhängen und Archiven

Ein Anhang, der sich nicht verarbeiten lässt, bricht das Dokument nicht ab und verschwindet nicht.

| Fall | Text an der Stelle | Warnung |
|---|---|---|
| Typ nicht unterstützt | `[Anhang nicht unterstützt]` | `attachment_unsupported` |
| defekt, verschlüsselt, Zeitüberschreitung | `[Anhang konnte nicht verarbeitet werden]` | `attachment_failed:<grund>` |
| zu tief verschachtelt | `[Anhang nicht verarbeitet: Verschachtelung zu tief]` | `attachment_depth_exceeded` |
| verschlüsselter ZIP-Eintrag | `[Anhang nicht verarbeitet: verschlüsselt]` | `attachment_failed:encrypted` |
| über dem Anhangslimit | Hinweiszeile mit Anzahl | `attachments_omitted` |

Überlast (429) wird nicht in einen Marker verwandelt, sondern durchgereicht.

## Statuscodes

400 ungültiger Request oder fremde URL · 401 · 413 zu groß, Pixel- oder Zip-Bombe · 415 unbekannter Typ, ZIP ohne
Freigabe · 422 leer, defekt, verschlüsselt, zu viele Seiten · 429 Überlast · 503 kein VLM für ein Dokument, das
eines braucht · 504 Zeitbudget, ohne dass eine Seite fertig wurde · 500 alle Seiten gescheitert.

## Offen

- **MSG ist nicht mit einer echten Outlook-Datei getestet.** Es gibt keine freie Bibliothek, die MSG schreibt; der
  Test prüft nur die Abbildung der Felder mit einem Platzhalter-Objekt und den Fehlerfall. Eingebettete Nachrichten
  und OLE-Objekte in MSG kann `python-oxmsg` nicht lesen; sie erscheinen als `[Anhang nicht unterstützt]`.
- Kopfzeilen von E-Mails stehen so im Ergebnis, wie der Absender sie geschrieben hat (Datum nicht umgerechnet).
- `Bcc`, `Reply-To` und weitere Header werden nicht ausgegeben.
- MHTML (gespeicherte Webseiten) wird als E-Mail erkannt und über den HTML-Teil gelesen; nicht eigens getestet.
