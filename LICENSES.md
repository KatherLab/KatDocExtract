# Lizenzen der Abhängigkeiten

Erzeugt mit `uv run --no-dev python scripts/check_licenses.py --write`. Nicht von Hand bearbeiten.

Regel: nur permissive Lizenzen (MIT, BSD, Apache-2.0, ISC, PSF, MPL-2.0 o. ä.). GPL/AGPL/LGPL brechen den Build.

## Direkte Abhängigkeiten

| Paket | Version | Lizenz |
|---|---|---|
| charset-normalizer | 3.5.3 | MIT |
| fastapi | 0.168.0 | MIT |
| olefile | 0.47 | BSD License |
| pydantic-settings | 2.16.4 | MIT |
| python-multipart | 0.0.34 | Apache-2.0 |
| uvicorn | 0.56.0 | BSD-3-Clause |

## Transitive Abhängigkeiten

| Paket | Version | Lizenz |
|---|---|---|
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| ast-serialize | 0.13.1 | MIT |
| click | 8.5.1 | BSD-3-Clause |
| h11 | 0.16.0 | MIT License |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httptools | 0.9.0 | MIT |
| httpx2 | 2.18.1 | BSD-3-Clause |
| idna | 3.22 | BSD-3-Clause |
| iniconfig | 2.3.1 | MIT |
| librt | 0.17.0 | MIT |
| mypy | 2.4.1 | MIT |
| mypy-extensions | 1.2.0 | MIT |
| opentelemetry-api | 1.46.1 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pathspec | 1.1.1 | Mozilla Public License 2.0 (MPL 2.0) |
| pluggy | 1.7.0 | MIT License |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| pygments | 2.21.0 | BSD-2-Clause |
| pytest | 9.2.0 | MIT |
| pytest-asyncio | 1.5.0 | Apache-2.0 |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| pyyaml | 6.0.4 | MIT License |
| ruff | 0.17.7 | MIT |
| starlette | 1.10.0 | BSD-3-Clause |
| truststore | 0.10.5 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| uvloop | 0.24.0 | Apache Software License OR MIT License |
| watchfiles | 1.3.0 | MIT License |
| websockets | 17.4 | BSD-3-Clause |

## Separate Prozesse (nicht gelinkt)

| Komponente | Lizenz | Hinweis |
|---|---|---|
| LibreOffice | MPL-2.0 | läuft als eigener Prozess (ab Meilenstein 2) |
