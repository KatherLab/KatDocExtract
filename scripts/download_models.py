"""Fetch the Docling models the PDF pipeline needs (layout and table structure) into a directory.

    uv run python scripts/download_models.py models

This is the only step that talks to Hugging Face. It runs at image build time (or once on a
developer machine); the service itself runs offline with DOCLING_ARTIFACTS_PATH pointing here.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path


def main() -> int:
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "models")
    from docling.utils.model_downloader import download_models

    download_models(
        output_dir=target,
        progress=False,
        with_layout=True,
        with_tableformer=True,
        with_tableformer_v2=False,
        with_form_field_classifier=False,
        with_code_formula=False,
        with_picture_classifier=False,
        with_rapidocr=False,
        with_easyocr=False,
    )
    # Only the PyTorch layout model is used; the ONNX variant is fetched alongside and not needed.
    for extra in target.glob("*-onnx"):
        shutil.rmtree(extra)
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file()) / 1e6
    print(f"{target}: {size:.0f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
