# syntax=docker/dockerfile:1

# ---------- builder: resolve and install Python dependencies ----------
FROM python:3.12-slim-trixie AS builder
COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
# Docling's layout and table models are baked into the image: the service never downloads anything.
COPY scripts/download_models.py ./scripts/download_models.py
RUN .venv/bin/python scripts/download_models.py /opt/models
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

# ---------- base: system packages shared by runtime and test ----------
FROM python:3.12-slim-trixie AS base
# LibreOffice runs as a separate process and only converts legacy formats (DOC/XLS/PPT/RTF/ODG).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui libreoffice-draw-nogui \
        fonts-liberation2 fonts-dejavu-core fonts-crosextra-carlito fonts-crosextra-caladea \
    && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TMPDIR=/tmp \
    HOME=/tmp \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    DOCLING_ARTIFACTS_PATH=/opt/models
COPY --from=builder /opt/models /opt/models
WORKDIR /app

# ---------- test: runtime plus dev tools, used by CI and local verification ----------
FROM base AS test
COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /usr/local/bin/uv
# HOME is /tmp here: pin the cache to the build cache mount so it does not end up in the image.
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/venv UV_CACHE_DIR=/root/.cache/uv
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-install-project
COPY src ./src
COPY tests ./tests
COPY eval ./eval
COPY deploy ./deploy
COPY scripts ./scripts
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked
CMD ["uv", "run", "--no-sync", "pytest", "-q"]

# ---------- runtime ----------
FROM base AS runtime
RUN useradd --system --uid 10001 --no-create-home --home-dir /tmp katdoc
COPY --from=builder /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH
USER 10001
EXPOSE 3001 9464
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:3001/ready', timeout=4).status == 200 else 1)"]
CMD ["katdocextract"]
