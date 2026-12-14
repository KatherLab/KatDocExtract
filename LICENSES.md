# Lizenzen der Abhängigkeiten

Erzeugt mit `uv run --no-dev python scripts/check_licenses.py --write`. Nicht von Hand bearbeiten.

Regel: nur permissive Lizenzen (MIT, BSD, Apache-2.0, ISC, PSF, MPL-2.0 o. ä.). GPL/AGPL/LGPL brechen den Build.

## Direkte Abhängigkeiten

| Paket | Version | Lizenz |
|---|---|---|
| charset-normalizer | 3.5.3 | MIT |
| docling-slim | 2.158.0 | MIT |
| fastapi | 0.168.0 | MIT |
| httpx2 | 2.18.1 | BSD-3-Clause |
| olefile | 0.47 | BSD License |
| opencv-python-headless | 4.14.0.94 | Apache Software License |
| pillow | 13.0.0 | MIT-CMU |
| pillow-heif | 1.9.0 | BSD-3-Clause |
| pydantic-settings | 2.16.4 | MIT |
| pypdfium2 | 5.15.2 | BSD-3-Clause, Apache-2.0, dependency licenses |
| python-multipart | 0.0.34 | Apache-2.0 |
| pyyaml | 6.0.4 | MIT License |
| torch | 2.15.0 | Apache-2.0 AND Apache-2.0 WITH LLVM-exception AND BSD-2-Clause AND BSD-3-Clause AND BSL-1.0 AND ISC AND MIT AND Zlib |
| torchvision | 0.29.2 | BSD |
| uvicorn | 0.56.0 | BSD-3-Clause |

## Transitive Abhängigkeiten

| Paket | Version | Lizenz |
|---|---|---|
| accelerate | 1.16.0 | Apache Software License |
| annotated-doc | 0.0.7 | MIT |
| annotated-types | 0.8.0 | MIT |
| anyio | 4.16.0 | MIT |
| ast-serialize | 0.13.1 | MIT |
| attrs | 26.1.0 | MIT |
| beautifulsoup4 | 4.15.0 | MIT License |
| certifi | 2026.11.20 | Mozilla Public License 2.0 (MPL 2.0) |
| click | 8.5.1 | BSD-3-Clause |
| defusedxml | 0.7.1 | Python Software Foundation License |
| doclang | 0.11.0 | Apache-2.0 |
| docling-core | 2.110.0 | MIT |
| docling-ibm-models | 4.0.5 | MIT |
| docling-parse | 7.29.1 | MIT |
| et-xmlfile | 2.0.0 | MIT License |
| filelock | 4.5.3 | MIT |
| filetype | 1.2.0 | MIT License |
| fsspec | 2026.9.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT License |
| hf-xet | 1.8.2 | Apache-2.0 |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| httptools | 0.9.0 | MIT |
| huggingface-hub | 2.7.0 | Apache Software License |
| idna | 3.22 | BSD-3-Clause |
| iniconfig | 2.3.1 | MIT |
| jinja2 | 3.1.6 | BSD License |
| jsonref | 1.1.0 | MIT |
| jsonschema | 4.26.0 | MIT |
| jsonschema-specifications | 2025.9.1 | MIT |
| kernels | 0.19.1 | Apache-2.0 |
| langcodes | 3.5.1 | MIT License |
| latex2mathml | 3.81.1 | MIT |
| librt | 0.17.0 | MIT |
| lxml | 6.2.1 | BSD-3-Clause |
| mail-parser | 4.15.0 | Apache-2.0 |
| markdown-it-py | 4.3.0 | MIT License |
| marko | 2.2.6 | MIT |
| markupsafe | 3.0.4 | BSD-3-Clause |
| mdurl | 0.1.2 | MIT License |
| mpmath | 1.3.0 | BSD License |
| mypy | 2.4.1 | MIT |
| mypy-extensions | 1.2.0 | MIT |
| networkx | 3.7 | BSD-3-Clause |
| numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| odfdo | 3.28.0 | Apache-2.0 |
| openpyxl | 3.1.5 | MIT License |
| opentelemetry-api | 1.46.1 | Apache-2.0 |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause |
| pandas | 3.1.2 | BSD-3-Clause |
| pathspec | 1.1.1 | Mozilla Public License 2.0 (MPL 2.0) |
| pluggy | 1.7.0 | MIT License |
| psutil | 7.2.2 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| pygments | 2.21.0 | BSD-2-Clause |
| pylatexenc | 2.11 | MIT License |
| pytest | 9.2.0 | MIT |
| pytest-asyncio | 1.5.0 | Apache-2.0 |
| python-dateutil | 4.0.0 | BSD-3-Clause |
| python-docx | 1.2.0 | MIT License |
| python-dotenv | 1.2.4 | BSD-3-Clause |
| python-oxmsg | 0.0.2 | MIT License |
| python-pptx | 1.0.2 | MIT License |
| referencing | 0.37.0 | MIT |
| regex | 2026.12.10 | Apache-2.0 AND CNRI-Python |
| reportlab | 5.1.3 | BSD License |
| requests | 2.34.2 | Apache Software License |
| rich | 15.0.0 | MIT License |
| rpds-py | 2026.9.1 | MIT |
| rtree | 1.4.1 | MIT |
| ruff | 0.17.7 | MIT |
| safetensors | 0.8.0 | Apache Software License |
| scipy | 1.18.1 | BSD License |
| setuptools | 84.2.1 | MIT |
| shellingham | 1.5.4 | ISC License (ISCL) |
| soupsieve | 4.1.5 | MIT |
| starlette | 1.10.0 | BSD-3-Clause |
| sympy | 1.14.0 | BSD License |
| tabulate | 0.10.0 | MIT |
| tokenizers | 0.23.3 | Apache Software License |
| tomlkit | 0.15.3 | MIT |
| tqdm | 4.70.1 | MPL-2.0 AND MIT |
| transformers | 5.27.1 | Apache 2.0 License |
| truststore | 0.10.5 | MIT |
| typer | 0.27.3 | MIT |
| types-pyyaml | 6.0.12.20261206 | Apache-2.0 |
| typing-extensions | 4.16.0 | PSF-2.0 |
| typing-inspection | 0.4.5 | MIT |
| tzdata | 2026.6 | Apache-2.0 |
| urllib3 | 2.8.0 | MIT |
| uvloop | 0.24.0 | Apache Software License OR MIT License |
| watchfiles | 1.3.0 | MIT License |
| websockets | 17.4 | BSD-3-Clause |
| xlsxwriter | 3.3.6 | BSD-2-Clause |

## Separate Prozesse (nicht gelinkt)

| Komponente | Lizenz | Hinweis |
|---|---|---|
| LibreOffice | MPL-2.0 | läuft als eigener Prozess (ab Meilenstein 2) |
