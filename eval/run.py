"""Run the corpus through the service and score the result.

    uv run python -m eval.generate
    uv run python -m eval.run --name gemma4                 # in-process, settings from .env
    uv run python -m eval.run --name prod --url http://host:3001 --api-key ...

Writes eval/out/<name>.json and eval/out/<name>.md. With EVAL_EXTRA_DIR set, documents from that
folder are scored too; of those only numbers end up in the report: no file names, no text.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eval.client import Target
from eval.generate import CORPUS
from eval.metrics import Scores, score
from katdocextract.vlm.output import find_loop

OUT = Path(__file__).parent / "out"

# Acceptance thresholds for the synthetic set (brief, section 9.3). Not to be lowered silently.
THRESHOLDS: dict[str, dict[str, float]] = {
    "digital": {"cer": 0.005, "number_fidelity": 1.0},
    "scan_clean": {"cer": 0.02, "number_fidelity": 0.995},
    "scan_noisy": {"cer": 0.05, "number_fidelity": 0.98},
}
LABELS = {
    "digital": "Digital und Office",
    "scan_clean": "Saubere Scans (300 dpi)",
    "scan_noisy": "Verrauschte Scans (200 dpi, schräg)",
    "special": "Sonderfälle (ohne Schwelle)",
    "broken": "Fehlerfälle",
    "extra": "Externe Dokumente (EVAL_EXTRA_DIR)",
}


@dataclass
class Doc:
    id: str
    data: bytes
    name: str  # what the service is told the file is called (neutral for external documents)
    category: str
    truth: str | None = None
    expected_status: int = 200
    kinds: list[str] | None = None
    vlm: str = ""
    private: bool = False


@dataclass
class Result:
    id: str
    category: str
    status: int
    expected_status: int
    seconds: list[float] = field(default_factory=list)
    vlm_calls: int | None = None
    pages: int = 0
    methods: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    scores: dict[str, Any] | None = None
    problems: list[str] = field(default_factory=list)


def load_corpus(root: Path, only: str = "") -> list[Doc]:
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    docs = []
    for item in manifest:
        path = root / item["id"]
        if only and only not in item["id"]:
            continue
        if not path.is_file():
            if item.get("legacy"):
                continue
            raise SystemExit(f"{path} is missing. Run: uv run python -m eval.generate")
        truth_path = root / f"{item['id']}.gt.md"
        docs.append(
            Doc(
                id=item["id"],
                data=path.read_bytes(),
                name=f"document{path.suffix}",
                category=item["category"],
                truth=truth_path.read_text(encoding="utf-8") if truth_path.is_file() else None,
                expected_status=item.get("expected_status", 200),
                kinds=item.get("kinds"),
                vlm=item.get("vlm", ""),
            )
        )
    return docs


def load_extra(root: Path) -> list[Doc]:
    """Documents supplied by the operator. Identified by a running number, never by name."""
    files = sorted(
        (p for p in root.rglob("*") if p.is_file() and not p.name.endswith(".gt.md") and not p.name.startswith(".")),
        key=lambda p: hashlib.sha256(p.read_bytes()).hexdigest(),
    )
    docs = []
    for number, path in enumerate(files, start=1):
        truth = next(
            (t for t in (path.with_name(path.name + ".gt.md"), path.with_suffix(".gt.md")) if t.is_file()), None
        )
        docs.append(
            Doc(
                id=f"extra-{number:03d}",
                data=path.read_bytes(),
                name=f"document{path.suffix.lower()}",
                category="extra",
                truth=truth.read_text(encoding="utf-8") if truth else None,
                private=True,
            )
        )
    return docs


def evaluate(doc: Doc, target: Target, repeat: int, save_to: Path | None) -> Result:
    result = Result(doc.id, doc.category, 0, doc.expected_status)
    reply = None
    for _ in range(max(1, repeat)):
        reply = target.ocr(doc.data, doc.name)
        result.seconds.append(round(reply.seconds, 3))
    assert reply is not None
    result.status, result.vlm_calls = reply.status, reply.vlm_calls
    if reply.status != doc.expected_status:
        result.problems.append(f"status {reply.status} statt {doc.expected_status}")
    if reply.status != 200:
        return result
    pages = reply.body.get("pages", [])
    result.pages = len(pages)
    result.methods = [p.get("x_extraction", {}).get("method", "?") for p in pages]
    result.warnings = sorted({w for p in pages for w in p.get("x_extraction", {}).get("warnings", [])})
    texts = [p.get("markdown", "") for p in pages]
    if any(find_loop(t) is not None for t in texts):
        result.problems.append("Wiederholungsschleife in der Ausgabe")
    output = "\n\n".join(texts)
    if save_to is not None and not doc.private:
        save_to.mkdir(parents=True, exist_ok=True)
        (save_to / f"{doc.id}.md").write_text(output, encoding="utf-8")
    if doc.truth is None:
        return result
    if doc.truth.strip() and any(not t.strip() for t in texts) and not doc.private and doc.category != "special":
        result.problems.append("leere Seite bei nicht-leerer Eingabe")
    scores: Scores = score(output, doc.truth)
    result.scores = scores.as_dict()
    limits = THRESHOLDS.get(doc.category)
    if limits:
        if scores.cer >= limits["cer"]:
            result.problems.append(f"CER {scores.cer:.2%} ≥ {limits['cer']:.1%}")
        if scores.number_fidelity < limits["number_fidelity"]:
            result.problems.append(f"Zahlentreue {scores.number_fidelity:.1%} < {limits['number_fidelity']:.1%}")
    if doc.category == "digital" and doc.vlm == "none" and result.vlm_calls:
        result.problems.append(f"{result.vlm_calls} VLM-Aufrufe bei digitalem Dokument")
    return result


def classification(docs: list[Doc]) -> list[dict[str, Any]]:
    """Does the page classifier see what the generator built?"""
    from katdocextract.pipeline.pdf_worker import PdfOptions, inspect_pdf

    rows = []
    for doc in docs:
        if doc.kinds:
            pages = inspect_pdf(doc.data, PdfOptions(), 10_000)
            got = [p.kind for p in pages]
            features = [
                {"visible": p.visible, "image_share": p.image_share, "invisible_share": p.invisible_share}
                for p in pages
            ]
            rows.append({"id": doc.id, "expected": doc.kinds, "got": got, "ok": got == doc.kinds, "features": features})
    return rows


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def aggregate(results: list[Result]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for category in dict.fromkeys(r.category for r in results):
        group = [r for r in results if r.category == category]
        scored = [r for r in group if r.scores]
        chars = sum(r.scores["chars"] for r in scored)  # type: ignore[index]
        total = sum(r.scores["numbers_total"] for r in scored)  # type: ignore[index]
        missing = sum(r.scores["numbers_missing"] for r in scored)  # type: ignore[index]
        tables = [r.scores["table_f1"] for r in scored if r.scores["table_f1"] is not None]  # type: ignore[index]
        seconds = [statistics.median(r.seconds) for r in group if r.seconds]
        entry: dict[str, Any] = {
            "documents": len(group),
            "status_ok": sum(1 for r in group if r.status == r.expected_status),
            "latency_p50": round(percentile(seconds, 0.5), 2),
            "latency_p95": round(percentile(seconds, 0.95), 2),
            "failing": [r.id for r in group if r.problems],
        }
        if scored:
            entry.update(
                cer=sum(r.scores["cer"] * r.scores["chars"] for r in scored) / max(1, chars),  # type: ignore[index]
                wer=statistics.fmean(r.scores["wer"] for r in scored),  # type: ignore[index]
                number_fidelity=(total - missing) / total if total else 1.0,
                numbers_total=total,
                numbers_missing=missing,
                table_f1=statistics.fmean(tables) if tables else None,
                reading_order=statistics.fmean(r.scores["reading_order"] for r in scored),  # type: ignore[index]
                hallucination=statistics.fmean(r.scores["hallucination"] for r in scored),  # type: ignore[index]
            )
            limits = THRESHOLDS.get(category)
            if limits:
                entry["passed"] = (
                    entry["cer"] < limits["cer"]
                    and entry["number_fidelity"] >= limits["number_fidelity"]
                    and not entry["failing"]
                )
        out[category] = entry
    return out


def pct(value: float | None, digits: int = 2) -> str:
    return "–" if value is None else f"{value * 100:.{digits}f} %".replace(".", ",")


def report(name: str, config: dict[str, Any], results: list[Result], kinds: list[dict[str, Any]]) -> str:
    summary = aggregate(results)
    lines = [f"# Eval-Report: {name}", "", "Konfiguration: " + ", ".join(f"`{k}={v}`" for k, v in config.items()), ""]
    lines += [
        "## Zusammenfassung",
        "",
        "| Kategorie | Dok. | CER | WER | Zahlentreue | Tabellen-F1 | Reihenfolge | Fremdwörter | p50 | p95 | Abnahme |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for category, entry in summary.items():
        if "cer" not in entry:
            continue
        verdict = {True: "bestanden", False: "**nicht bestanden**", None: "–"}[entry.get("passed")]
        missing = (
            f" ({entry['numbers_missing']} von {entry['numbers_total']} fehlen)" if entry["numbers_missing"] else ""
        )
        lines.append(
            f"| {LABELS.get(category, category)} | {entry['documents']} | {pct(entry['cer'])} | {pct(entry['wer'])} | "
            f"{pct(entry['number_fidelity'], 1)}{missing} | {pct(entry['table_f1'], 1)} | {pct(entry['reading_order'], 0)} | "
            f"{pct(entry['hallucination'], 1)} | {entry['latency_p50']} s | {entry['latency_p95']} s | {verdict} |"
        )
    lines += [
        "",
        "Schwellen: Digital/Office CER < 0,5 %, Zahlentreue 100 %, keine VLM-Aufrufe. Saubere Scans CER < 2 %, Zahlentreue ≥ 99,5 %. Verrauschte Scans CER < 5 %, Zahlentreue ≥ 98 %.",
        "",
    ]
    lines += [
        "## Dokumente",
        "",
        "| Dokument | Seiten | Methode | CER | Zahlentreue | Tabellen-F1 | Reihenfolge | Fremdwörter | VLM-Aufrufe | Zeit | Auffälligkeiten |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if r.category == "broken":
            continue
        s = r.scores or {}
        fidelity = pct(s.get("number_fidelity"), 1) + (
            f" (−{s['numbers_missing']})" if s.get("numbers_missing") else ""
        )
        notes = "; ".join([*r.problems, *([f"Warnungen: {', '.join(r.warnings)}"] if r.warnings else [])]) or "–"
        calls = "?" if r.vlm_calls is None else str(r.vlm_calls)
        lines.append(
            f"| {r.id} | {r.pages} | {'/'.join(dict.fromkeys(r.methods)) or '–'} | {pct(s.get('cer'))} | {fidelity if s else '–'} | "
            f"{pct(s.get('table_f1'), 1)} | {pct(s.get('reading_order'), 0)} | {pct(s.get('hallucination'), 1)} | {calls} | "
            f"{statistics.median(r.seconds):.1f} s | {notes} |"
        )
    broken = [r for r in results if r.category == "broken"]
    if broken:
        lines += ["", "## Fehlerfälle", "", "| Dokument | erwartet | erhalten | |", "|---|---|---|---|"]
        lines += [
            f"| {r.id} | {r.expected_status} | {r.status} | {'ok' if r.status == r.expected_status else '**falsch**'} |"
            for r in broken
        ]
    if kinds:
        lines += [
            "",
            "## Seitenklassifikation",
            "",
            "Schwellen: Textebene ab 20 sichtbaren Zeichen; Scan mit OCR-Ebene ab 50 % Bildfläche und 50 % unsichtbarem Text.",
            "",
            "| Dokument | erwartet | erkannt | sichtbare Zeichen | Bildanteil | unsichtbarer Text | |",
            "|---|---|---|---|---|---|---|",
        ]
        for k in kinds:
            f = k.get("features", [])
            lines.append(
                f"| {k['id']} | {', '.join(k['expected'])} | {', '.join(k['got'])} | "
                f"{', '.join(str(x['visible']) for x in f)} | {', '.join(f'{x["image_share"]:.0%}' for x in f)} | "
                f"{', '.join(f'{x["invisible_share"]:.0%}' for x in f)} | {'ok' if k['ok'] else '**falsch**'} |"
            )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", default="run", help="name of the report files")
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--url", help="base URL of a running service; default: run in-process")
    parser.add_argument("--api-key", default=os.environ.get("KATDOC_API_KEY", ""))
    parser.add_argument("--repeat", type=int, default=1, help="requests per document (latency is the median)")
    parser.add_argument("--only", default="", help="only documents whose id contains this text")
    parser.add_argument("--save-outputs", action="store_true", help="keep the extracted Markdown of corpus documents")
    parser.add_argument("--strict", action="store_true", help="exit code 1 when an acceptance threshold is missed")
    args = parser.parse_args()

    docs = load_corpus(args.corpus, args.only)
    extra_dir = os.environ.get("EVAL_EXTRA_DIR", "")
    if extra_dir and not args.only:
        docs += load_extra(Path(extra_dir))
    target = Target(args.url, args.api_key)
    try:
        results = []
        for number, doc in enumerate(docs, start=1):
            result = evaluate(doc, target, args.repeat, OUT / args.name if args.save_outputs else None)
            results.append(result)
            cer = f"CER {result.scores['cer']:.2%}" if result.scores else ""
            print(
                f"[{number}/{len(docs)}] {doc.id}: {result.status} {result.seconds[-1]:.1f}s {cer} {'; '.join(result.problems)}",
                file=sys.stderr,
            )
        config = target.description
    finally:
        target.close()
    kinds = classification([d for d in docs if not d.private])
    OUT.mkdir(parents=True, exist_ok=True)
    payload = {
        "name": args.name,
        "config": config,
        "summary": aggregate(results),
        "documents": [vars(r) for r in results],
        "classification": kinds,
    }
    (OUT / f"{args.name}.json").write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
    (OUT / f"{args.name}.md").write_text(report(args.name, config, results, kinds), encoding="utf-8")
    print(f"{OUT / args.name}.md")
    failed = [c for c, e in payload["summary"].items() if e.get("passed") is False]
    return 1 if args.strict and failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
