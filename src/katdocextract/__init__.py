"""KatDocExtract v2 – Mistral-OCR-compatible document extraction."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("katdocextract")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.0.0"
