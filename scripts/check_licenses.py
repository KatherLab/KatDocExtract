"""License gate: every installed runtime dependency must carry an allow-listed permissive license.

    uv run --no-dev python scripts/check_licenses.py           # check, exit 1 on violation
    uv run --no-dev python scripts/check_licenses.py --write   # also regenerate LICENSES.md

Only the standard library is used so the gate itself adds no dependency.
"""

from __future__ import annotations

import re
import sys
import tomllib
from importlib.metadata import Distribution, distributions
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ALLOWED = re.compile(
    r"\b(MIT|BSD|Apache|ISC|PSF|Python Software Foundation|MPL|Mozilla Public|Unlicense|0BSD|Zlib|HPND|CC0|"
    r"Python-2\.0|CNRI-Python|MIT-CMU|BlueOak)\b",
    re.IGNORECASE,
)
FORBIDDEN = re.compile(r"\b(A?GPL|LGPL|GNU|SSPL|EUPL|CC-BY-NC|Commons Clause|BUSL|Proprietary)\b", re.IGNORECASE)

# Packages whose metadata is missing or ambiguous. Each entry needs a verified license and a source.
OVERRIDES: dict[str, str] = {}


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def license_of(dist: Distribution) -> str:
    meta = dist.metadata
    name = normalise(meta["Name"])
    if name in OVERRIDES:
        return OVERRIDES[name]
    if meta.get("License-Expression"):
        return str(meta["License-Expression"])
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    classifiers = [c for c in classifiers if c != "OSI Approved"]
    if classifiers:
        return " OR ".join(classifiers)
    text = (meta.get("License") or "").strip()
    return text.splitlines()[0][:80] if text else "UNKNOWN"


def verdict(license_text: str) -> str:
    if FORBIDDEN.search(license_text):
        # Dual licenses such as "MIT OR GPL-2.0" are acceptable: we take the permissive option.
        options = re.split(r"\s+OR\s+", license_text, flags=re.IGNORECASE)
        if not any(ALLOWED.search(o) and not FORBIDDEN.search(o) for o in options):
            return "forbidden"
        return "ok"
    return "ok" if ALLOWED.search(license_text) else "unknown"


def main() -> int:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    direct = {normalise(re.split(r"[\[<>=!~; ]", d, maxsplit=1)[0]) for d in project["dependencies"]}
    own = normalise(project["name"])

    rows = []
    for dist in distributions():
        name = normalise(dist.metadata["Name"])
        if name == own:
            continue
        lic = license_of(dist)
        rows.append((name, dist.version, lic, verdict(lic)))
    rows.sort()

    bad = [r for r in rows if r[3] != "ok"]
    for name, ver, lic, why in bad:
        print(f"LICENSE VIOLATION ({why}): {name} {ver}: {lic}")

    if "--write" in sys.argv:
        lines = [
            "# Lizenzen der Abhängigkeiten",
            "",
            "Erzeugt mit `uv run --no-dev python scripts/check_licenses.py --write`. Nicht von Hand bearbeiten.",
            "",
            "Regel: nur permissive Lizenzen (MIT, BSD, Apache-2.0, ISC, PSF, MPL-2.0 o. ä.). "
            "GPL/AGPL/LGPL brechen den Build.",
            "",
            "## Direkte Abhängigkeiten",
            "",
            "| Paket | Version | Lizenz |",
            "|---|---|---|",
            *[f"| {n} | {v} | {lic} |" for n, v, lic, _ in rows if n in direct],
            "",
            "## Transitive Abhängigkeiten",
            "",
            "| Paket | Version | Lizenz |",
            "|---|---|---|",
            *[f"| {n} | {v} | {lic} |" for n, v, lic, _ in rows if n not in direct],
            "",
            "## Separate Prozesse (nicht gelinkt)",
            "",
            "| Komponente | Lizenz | Hinweis |",
            "|---|---|---|",
            "| LibreOffice | MPL-2.0 | läuft als eigener Prozess (ab Meilenstein 2) |",
            "",
        ]
        (ROOT / "LICENSES.md").write_text("\n".join(lines), encoding="utf-8")

    missing = direct - {r[0] for r in rows}
    if missing:
        print(f"Direct dependencies not installed: {sorted(missing)}")
        return 1
    print(f"{len(rows)} packages checked, {len(bad)} violations.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
