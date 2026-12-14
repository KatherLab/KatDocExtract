"""Latency against the performance targets (brief, section 7).

    uv run python -m eval.bench --runs 5                 # in-process
    uv run python -m eval.bench --url http://host:3001 --api-key ... --runs 10 --with-100

Targets are defined for 8 vCPUs with the vision model on separate hardware; numbers from a
laptop or a VM are indicative only.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from collections.abc import Callable
from typing import Any

from eval import build
from eval.client import Target
from eval.run import OUT, percentile

# name, builder, file suffix, p50 target, p95 target (seconds)
CASES: list[tuple[str, Callable[[], bytes], str, float, float]] = [
    ("DOCX, 5 Seiten", lambda: build.bench_docx(5), ".docx", 1.5, 3.0),
    ("Digitales PDF, 10 Seiten", lambda: build.bench_pdf(10), ".pdf", 5.0, 10.0),
    ("Gescanntes PDF, 10 Seiten", lambda: build.bench_scan(10), ".pdf", 20.0, 40.0),
    ("Foto", lambda: _photo(), ".jpg", 5.0, 10.0),
]
BIG = ("Gescanntes PDF, 100 Seiten", lambda: build.bench_scan(100, dpi=150), ".pdf", 300.0, 300.0)


def _photo() -> bytes:
    page = build.render_pdf(build.bench_pdf(1), 200)[0]
    buf = io.BytesIO()
    build.photo_of(page, seed=7).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", default="bench")
    parser.add_argument("--url")
    parser.add_argument("--api-key", default=os.environ.get("KATDOC_API_KEY", ""))
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--with-100", action="store_true", help="also the 100-page scan (one run)")
    args = parser.parse_args()

    cases = [*CASES, *([BIG] if args.with_100 else [])]
    target = Target(args.url, args.api_key)
    rows: list[dict[str, Any]] = []
    try:
        for label, builder, suffix, p50_target, p95_target in cases:
            data = builder()
            runs = 1 if builder is BIG[1] else args.runs
            target.ocr(data, f"document{suffix}") if runs > 1 else None  # one warm-up request
            seconds, statuses, calls, failed_pages = [], set(), None, 0
            for _ in range(runs):
                reply = target.ocr(data, f"document{suffix}")
                seconds.append(reply.seconds)
                statuses.add(reply.status)
                calls = reply.vlm_calls
                failed_pages = sum(
                    1
                    for p in reply.body.get("pages", [])
                    if any(w.startswith("page_failed") for w in p.get("x_extraction", {}).get("warnings", []))
                )
            p50, p95 = percentile(seconds, 0.5), percentile(seconds, 0.95)
            ok = statuses == {200} and failed_pages == 0 and p50 < p50_target and p95 < p95_target
            rows.append(
                {"case": label, "runs": runs, "p50": round(p50, 2), "p95": round(p95, 2), "target_p50": p50_target, "target_p95": p95_target,
                 "status": sorted(statuses), "vlm_calls": calls, "failed_pages": failed_pages, "ok": ok}
            )  # fmt: skip
            print(f"{label}: p50 {p50:.1f}s p95 {p95:.1f}s status {sorted(statuses)}", file=sys.stderr)
        config = target.description
    finally:
        target.close()

    lines = [f"# Benchmark: {args.name}", "", "Konfiguration: " + ", ".join(f"`{k}={v}`" for k, v in config.items()), "",
             "| Fall | Läufe | p50 | Ziel p50 | p95 | Ziel p95 | VLM-Aufrufe | Seiten ohne Ergebnis | |", "|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    for r in rows:
        calls = "?" if r["vlm_calls"] is None else r["vlm_calls"]
        lines.append(
            f"| {r['case']} | {r['runs']} | {r['p50']} s | < {r['target_p50']:g} s | {r['p95']} s | < {r['target_p95']:g} s | {calls} | "
            f"{r['failed_pages']} | {'erfüllt' if r['ok'] else '**nicht erfüllt**'} |"
        )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{args.name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (OUT / f"{args.name}.json").write_text(
        json.dumps({"name": args.name, "config": config, "cases": rows}, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
