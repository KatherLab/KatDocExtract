"""The synthetic content all corpus documents are built from, and its ground truth as Markdown.

Everything here is invented. Names, dates and values come from a seeded generator, so the corpus
is reproducible and the ground truth is known exactly.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

# A block is one of:
#   ("h", level, text) · ("p", text) · ("l", [items]) · ("t", rows) · ("m", title, rows)
# "m" is a table whose first row is one merged cell.
Block = tuple

_PATIENTS = ["Max Mustermann", "Erika Musterfrau", "Jonas Beispiel", "Hülya Özdemir-Größl"]
_DOCTORS = ["Dr. med. A. Schäfer", "Prof. Dr. B. Müller-Lüdenscheidt", "Dr. C. Weiß"]
_WARDS = ["Station 3B", "Station M2", "Intensivstation I1"]
_DIAGNOSES = [
    "Hyperkaliämie ({k} mmol/l) bei akuter Nierenschädigung",
    "Arterielle Hypertonie, Erstdiagnose 2019",
    "Diabetes mellitus Typ 2, HbA1c {hba1c} %",
    "Ambulant erworbene Pneumonie rechts basal",
    "Vorhofflimmern, CHA2DS2-VASc-Score 3",
    "Z. n. Cholezystektomie 2011",
]
_LAB = [
    ("Hämoglobin", "g/dl", "12,0 – 16,0", 9.0, 16.5, 1),
    ("Leukozyten", "/nl", "4,0 – 10,0", 3.0, 18.0, 1),
    ("Thrombozyten", "/nl", "150 – 400", 90, 450, 0),
    ("Natrium", "mmol/l", "135 – 145", 128, 148, 0),
    ("Kalium", "mmol/l", "3,5 – 5,1", 3.0, 6.2, 1),
    ("Kreatinin", "µmol/l", "45 – 84", 50, 240, 0),
    ("Harnstoff", "mg/dl", "17 – 43", 15, 120, 0),
    ("CRP", "mg/dl", "≤ 0,5", 0.1, 18.0, 1),
    ("Glukose", "mg/dl", "70 – 99", 65, 280, 0),
    ("HbA1c", "%", "< 5,7", 5.0, 9.5, 1),
    ("TSH", "mU/l", "0,27 – 4,20", 0.1, 6.0, 2),
    ("GOT (AST)", "U/l", "< 35", 12, 140, 0),
    ("GPT (ALT)", "U/l", "< 35", 10, 160, 0),
    ("Gamma-GT", "U/l", "< 40", 9, 310, 0),
    ("Bilirubin gesamt", "mg/dl", "< 1,2", 0.2, 3.4, 1),
    ("LDH", "U/l", "< 250", 140, 520, 0),
    ("Troponin T hs", "ng/l", "< 14", 3, 95, 0),
    ("NT-proBNP", "pg/ml", "< 125", 40, 4800, 0),
    ("INR", "", "0,9 – 1,1", 0.9, 3.2, 2),
    ("pH (venös)", "", "7,32 – 7,42", 7.21, 7.46, 2),
    ("Laktat", "mmol/l", "0,5 – 2,2", 0.6, 4.8, 1),
    ("Ferritin", "µg/l", "30 – 400", 12, 900, 0),
    ("Calcium", "mmol/l", "2,15 – 2,55", 1.9, 2.8, 2),
    ("Phosphat", "mmol/l", "0,81 – 1,45", 0.6, 2.1, 2),
    ("Magnesium", "mmol/l", "0,66 – 1,07", 0.5, 1.2, 2),
    ("Albumin", "g/dl", "3,5 – 5,2", 2.4, 5.0, 1),
    ("Procalcitonin", "ng/ml", "< 0,5", 0.05, 6.0, 2),
    ("D-Dimere", "mg/l", "< 0,5", 0.2, 4.5, 2),
]
_MEDS = [
    ("Ramipril", "5 mg", "1-0-0"),
    ("Metformin", "1000 mg", "1-0-1"),
    ("Apixaban", "5 mg", "1-0-1"),
    ("Pantoprazol", "40 mg", "1-0-0"),
    ("Torasemid", "10 mg", "1-0-0"),
    ("Amoxicillin/Clavulansäure", "875/125 mg", "1-1-1"),
    ("Insulin glargin", "14 IE", "0-0-0-1"),
]


def de(value: float, digits: int) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


@dataclass(frozen=True)
class Letter:
    key: str
    header: str
    footer: str
    patient: str
    born: str
    doctor: str
    ward: str
    stay: tuple[str, str]
    vitals: str
    diagnoses: list[str]
    lab: list[list[str]]  # header row first
    meds: list[list[str]]
    paragraphs: list[str]
    scan_lines: list[str]  # the finding that is embedded as a scanned image
    values: dict[str, str] = field(default_factory=dict)


def make_letter(seed: int, lab_rows: int = 8) -> Letter:
    rng = random.Random(seed)  # noqa: S311 - reproducible test data, not security
    patient = rng.choice(_PATIENTS)
    born = f"{rng.randint(1, 28):02d}.{rng.randint(1, 12):02d}.{rng.randint(1938, 2001)}"
    day = rng.randint(1, 20)
    stay = (f"{day:02d}.04.2026", f"{day + rng.randint(3, 9):02d}.04.2026")
    lab = [["Parameter", "Wert", "Einheit", "Referenz"]]
    values = {}
    for name, unit, ref, low, high, digits in rng.sample(_LAB, lab_rows) if lab_rows < len(_LAB) else _LAB:
        value = de(rng.uniform(low, high), digits)
        if name == "CRP" and rng.random() < 0.3:
            value = "< 0,5"
        values[name] = value
        lab.append([name, value, unit, ref])
    k = values.get("Kalium", de(rng.uniform(5.2, 6.1), 1))
    hba1c = values.get("HbA1c", de(rng.uniform(6.0, 9.0), 1))
    height = de(rng.uniform(1.55, 1.95), 2)
    weight = de(rng.uniform(52, 118), 1)
    temp = de(rng.uniform(36.2, 39.4), 1)
    rr = f"{rng.randint(105, 175)}/{rng.randint(60, 100)}"
    vitals = (
        f"Größe {height} m, Gewicht {weight} kg, RR {rr} mmHg, Temperatur {temp} °C, "
        f"SpO2 {rng.randint(88, 99)} % unter Raumluft, Übelkeit ≥ {rng.randint(2, 6)} Tage."
    )
    diagnoses = [d.format(k=k, hba1c=hba1c) for d in rng.sample(_DIAGNOSES, 4)]
    meds = [list(m) for m in rng.sample(_MEDS, 4)]
    ef = rng.randint(35, 62)
    paragraphs = [
        f"Sehr geehrte Frau Kollegin, sehr geehrter Herr Kollege, wir berichten über {patient}, geb. {born}, "
        f"die/der sich vom {stay[0]} bis {stay[1]} in unserer stationären Behandlung befand.",
        f"Die Aufnahme erfolgte über die Notaufnahme wegen Schwäche und Übelkeit. {vitals}",
        f"Unter Infusionstherapie (NaCl 0,9 %, {rng.randint(1, 3)} × 500 ml/d) und Pausieren von Ramipril fiel das "
        f"Kalium von {k} auf {de(rng.uniform(4.0, 4.9), 1)} mmol/l. Die Diurese betrug {rng.randint(900, 2400)} ml/24 h, "
        f"die eGFR stieg auf {rng.randint(38, 75)} ml/min/1,73 m².",
        f"Echokardiographisch zeigte sich eine linksventrikuläre Ejektionsfraktion von {ef} % ohne relevante Vitien. "
        "Wir bitten um Kontrolle der Retentionswerte in 7 Tagen und um Wiedervorstellung bei Beschwerden.",
    ]
    scan_lines = [
        "Radiologischer Befund",
        f"Röntgen Thorax in 2 Ebenen vom {stay[0]}",
        f"Herzgröße {de(rng.uniform(12.5, 16.5), 1)} cm, Herz-Thorax-Quotient 0,{rng.randint(42, 58)}.",
        "Kein Pleuraerguss, kein Pneumothorax, keine Infiltrate.",
        f"Beurteilung: altersentsprechender Befund, Vergleich mit Voraufnahme vom 12.03.20{rng.randint(19, 25)}.",
    ]
    return Letter(
        key=f"brief{seed}",
        header="Universitätsklinikum Musterstadt · Klinik für Innere Medizin · Musterallee 1 · 01234 Musterstadt",
        footer="Telefon 01234 567-890 · Telefax 01234 567-899 · innere@uk-musterstadt.example",
        patient=patient,
        born=born,
        doctor=rng.choice(_DOCTORS),
        ward=rng.choice(_WARDS),
        stay=stay,
        vitals=vitals,
        diagnoses=diagnoses,
        lab=lab,
        meds=meds,
        paragraphs=paragraphs,
        scan_lines=scan_lines,
        values=values,
    )


MED_TITLE = "Medikation bei Entlassung"


def letter_blocks(letter: Letter, scan: bool = False) -> list[Block]:
    """The body of the letter in reading order, without running header and footer."""
    blocks: list[Block] = [
        ("h", 1, "Arztbrief"),
        ("p", letter.paragraphs[0]),
        ("h", 2, "Diagnosen"),
        ("l", letter.diagnoses),
        ("h", 2, "Verlauf"),
        ("p", letter.paragraphs[1]),
        ("p", letter.paragraphs[2]),
        ("h", 2, "Labor"),
        ("t", letter.lab),
        ("m", MED_TITLE, letter.meds),
        ("p", letter.paragraphs[3]),
    ]
    if scan:
        blocks += [("p", "Anlage: eingescannter Befund"), *[("p", line) for line in letter.scan_lines]]
    blocks.append(("p", f"Mit freundlichen kollegialen Grüßen, {letter.doctor}, {letter.ward}"))
    return blocks


def _row(cells: list[str]) -> str:
    return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"


def to_markdown(blocks: list[Block]) -> str:
    """Ground truth as Markdown. Merged cells are written as HTML, like the service does."""
    out = []
    for block in blocks:
        kind = block[0]
        if kind == "h":
            out.append("#" * block[1] + " " + block[2])
        elif kind == "p":
            out.append(block[1])
        elif kind == "l":
            out.append("\n".join(f"- {item}" for item in block[1]))
        elif kind == "t":
            rows = block[1]
            out.append("\n".join([_row(rows[0]), "|" + " --- |" * len(rows[0]), *(_row(r) for r in rows[1:])]))
        elif kind == "m":
            width = len(block[2][0])
            body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in block[2])
            out.append(f'<table><tbody><tr><td colspan="{width}">{block[1]}</td></tr>{body}</tbody></table>')
        else:  # pragma: no cover
            raise ValueError(kind)
    return "\n\n".join(out)
