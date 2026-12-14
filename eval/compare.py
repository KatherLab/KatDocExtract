"""Compare two configurations on the corpus.

    uv run python -m eval.compare --a dpi150 RENDER_DPI=150 --b dpi200 RENDER_DPI=200
    uv run python -m eval.compare --a qwen4 VLM_MODEL=qwen4 VLM_PROFILE=qwen4 \\
                                  --b deepseek VLM_MODEL=deepseek-ocr-2 VLM_PROFILE=deepseek-ocr-2
    uv run python -m eval.compare --a ocr-aus TRUST_SCANNER_OCR_LAYER=false --b ocr-an TRUST_SCANNER_OCR_LAYER=true
    uv run python -m eval.compare --a gemma4 --b qwen4          # two existing reports, nothing is run

Each side is a report name followed by environment overrides. A side with overrides is run
(in its own process); a side without is read from eval/out/<name>.json.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Any

from eval.run import LABELS, OUT, pct

ROWS = [
    ("cer", "CER", True),
    ("wer", "WER", True),
    ("number_fidelity", "Zahlentreue", False),
    ("table_f1", "Tabellen-F1", False),
    ("reading_order", "Reihenfolge", False),
    ("hallucination", "Fremdwörter", True),
]


def run_side(side: list[str], passthrough: list[str]) -> dict[str, Any]:
    name, overrides = side[0], side[1:]
    if overrides:
        env = dict(os.environ)
        for item in overrides:
            key, _, value = item.partition("=")
            env[key] = value
        subprocess.run([sys.executable, "-m", "eval.run", "--name", name, *passthrough], env=env, check=True)
    path = OUT / f"{name}.json"
    if not path.is_file():
        raise SystemExit(f"{path} not found: give overrides to run it, or run eval.run --name {name} first")
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def arrow(a: float | None, b: float | None, lower_is_better: bool) -> str:
    if a is None or b is None or abs(a - b) < 1e-9:
        return "="
    return "B besser" if (b < a) == lower_is_better else "A besser"


def render(a: dict[str, Any], b: dict[str, Any]) -> str:
    lines = [f"# Vergleich: {a['name']} (A) gegen {b['name']} (B)", ""]
    differing = {k for k in {*a["config"], *b["config"]} if a["config"].get(k) != b["config"].get(k)}
    for key in sorted(differing):
        lines.append(f"- `{key}`: A = `{a['config'].get(key)}`, B = `{b['config'].get(key)}`")
    for category, entry_a in a["summary"].items():
        entry_b = b["summary"].get(category)
        if not entry_b or "cer" not in entry_a or "cer" not in entry_b:
            continue
        lines += ["", f"## {LABELS.get(category, category)}", "", "| Metrik | A | B | |", "|---|---|---|---|"]
        for key, label, lower in ROWS:
            lines.append(
                f"| {label} | {pct(entry_a.get(key))} | {pct(entry_b.get(key))} | {arrow(entry_a.get(key), entry_b.get(key), lower)} |"
            )
        for key, label in (("latency_p50", "Latenz p50"), ("latency_p95", "Latenz p95")):
            lines.append(
                f"| {label} | {entry_a[key]} s | {entry_b[key]} s | {arrow(entry_a[key], entry_b[key], True)} |"
            )
        verdicts = {True: "bestanden", False: "nicht bestanden", None: "–"}
        lines.append(f"| Abnahme | {verdicts[entry_a.get('passed')]} | {verdicts[entry_b.get('passed')]} | |")
    docs_b = {d["id"]: d for d in b["documents"]}
    rows = []
    for doc in a["documents"]:
        other = docs_b.get(doc["id"])
        if not other or not doc.get("scores") or not other.get("scores"):
            continue
        sa, sb = doc["scores"], other["scores"]
        if (
            abs(sa["cer"] - sb["cer"]) >= 0.001
            or sa["numbers_missing"] != sb["numbers_missing"]
            or doc["vlm_calls"] != other["vlm_calls"]
        ):
            rows.append(
                f"| {doc['id']} | {pct(sa['cer'])} | {pct(sb['cer'])} | {sa['numbers_missing']} | {sb['numbers_missing']} | "
                f"{doc['vlm_calls']} | {other['vlm_calls']} | {doc['seconds'][-1]:.1f} s | {other['seconds'][-1]:.1f} s |"
            )
    if rows:
        lines += [
            "",
            "## Dokumente mit Unterschied",
            "",
            "| Dokument | CER A | CER B | fehlende Zahlen A | B | VLM-Aufrufe A | B | Zeit A | B |",
            "|---|---|---|---|---|---|---|---|---|",
            *rows,
        ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--a", nargs="+", required=True, metavar=("NAME", "KEY=VALUE"))
    parser.add_argument("--b", nargs="+", required=True, metavar=("NAME", "KEY=VALUE"))
    parser.add_argument("--only", default="", help="passed on to eval.run")
    args = parser.parse_args()
    passthrough = ["--only", args.only] if args.only else []
    a, b = run_side(args.a, passthrough), run_side(args.b, passthrough)
    text = render(a, b)
    path = OUT / f"compare-{a['name']}-{b['name']}.md"
    path.write_text(text, encoding="utf-8")
    print(text)
    print(path, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
