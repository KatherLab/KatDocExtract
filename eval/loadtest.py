"""Load test against a running service with the mixed corpus.

    uv run python -m eval.loadtest --url http://localhost:3001 --api-key ... --users 8 --duration 120

Every simulated user sends one document after the other, picked at random (seeded). Reports
throughput, status codes and latency per category. 429 (queue full) is expected under overload
and counted separately; it is the service protecting itself, not an error.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import random
import time
from collections import Counter, defaultdict
from pathlib import Path

from eval.generate import CORPUS
from eval.run import OUT, load_corpus, percentile


async def main_async(args: argparse.Namespace) -> int:
    import httpx2

    docs = [d for d in load_corpus(args.corpus) if d.category != "broken" or args.with_broken]
    payloads = [
        (d.category, {"document": {"type": "document_url", "document_url": "data:application/octet-stream;base64," + base64.b64encode(d.data).decode(), "document_name": d.name}})
        for d in docs
    ]  # fmt: skip
    latencies: dict[str, list[float]] = defaultdict(list)
    statuses: Counter[int] = Counter()
    errors: Counter[str] = Counter()
    stop_at = time.monotonic() + args.duration

    async def user(number: int, client: httpx2.AsyncClient) -> None:
        rng = random.Random(args.seed + number)  # noqa: S311
        while time.monotonic() < stop_at:
            category, payload = rng.choice(payloads)
            started = time.perf_counter()
            try:
                response = await client.post("/v1/ocr", json=payload)
            except Exception as exc:
                errors[type(exc).__name__] += 1
                continue
            statuses[response.status_code] += 1
            if response.status_code == 200:
                latencies[category].append(time.perf_counter() - started)
            elif response.status_code == 429:
                await asyncio.sleep(float(response.headers.get("retry-after", "1")))

    started = time.monotonic()
    async with httpx2.AsyncClient(
        base_url=args.url.rstrip("/"),
        headers={"Authorization": f"Bearer {args.api_key}"},
        timeout=args.timeout,
        trust_env=False,
    ) as client:
        await asyncio.gather(*(user(n, client) for n in range(args.users)))
    elapsed = time.monotonic() - started

    done = sum(len(v) for v in latencies.values())
    lines = [f"# Lasttest: {args.name}", "", f"{args.users} gleichzeitige Nutzer, {elapsed:.0f} s, {done} erfolgreiche Anfragen ({done / elapsed * 60:.1f} pro Minute).", "",
             "Statuscodes: " + ", ".join(f"{code}: {count}" for code, count in sorted(statuses.items())) + (f"; Verbindungsfehler: {dict(errors)}" if errors else ""), "",
             "| Kategorie | Anfragen | p50 | p95 | max |", "|---|---|---|---|---|"]  # fmt: skip
    for category, values in sorted(latencies.items()):
        lines.append(
            f"| {category} | {len(values)} | {percentile(values, 0.5):.1f} s | {percentile(values, 0.95):.1f} s | {max(values):.1f} s |"
        )
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{args.name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (OUT / f"{args.name}.json").write_text(
        json.dumps(
            {
                "users": args.users,
                "seconds": elapsed,
                "statuses": dict(statuses),
                "errors": dict(errors),
                "latencies": latencies,
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    print("\n".join(lines))
    unexpected = [code for code in statuses if code not in (200, 429) and not args.with_broken]
    return 1 if unexpected or errors else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", default="loadtest")
    parser.add_argument("--url", required=True)
    parser.add_argument("--api-key", default=os.environ.get("KATDOC_API_KEY", ""))
    parser.add_argument("--corpus", type=Path, default=CORPUS)
    parser.add_argument("--users", type=int, default=8)
    parser.add_argument("--duration", type=float, default=60)
    parser.add_argument("--timeout", type=float, default=330)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--with-broken", action="store_true", help="also send the broken documents")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
