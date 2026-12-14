"""Wire models. Requests ignore unknown fields; responses follow the Mistral OCR schema."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class DocumentRef(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str
    document_url: str | None = None
    image_url: str | dict[str, Any] | None = None
    file_id: str | None = None
    document_name: str | None = None


class OCRRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    document: DocumentRef
    model: str | None = None
    pages: list[int] | None = None
    image_limit: int | None = None
    image_min_size: int | None = None
    include_image_base64: bool | None = None


class OCRImage(BaseModel):
    id: str
    top_left_x: int | None = None
    top_left_y: int | None = None
    bottom_right_x: int | None = None
    bottom_right_y: int | None = None
    image_base64: str | None = None


class PageDimensions(BaseModel):
    dpi: int
    height: int
    width: int


class Extraction(BaseModel):
    method: Literal["docling", "vlm", "mixed", "passthrough", "none"]
    duration_ms: int
    warnings: list[str] = Field(default_factory=list)


class OCRPage(BaseModel):
    index: int
    markdown: str
    images: list[OCRImage] = Field(default_factory=list)
    dimensions: PageDimensions | None = None
    x_extraction: Extraction | None = None


class UsageInfo(BaseModel):
    pages_processed: int
    doc_size_bytes: int | None = None


class OCRResponse(BaseModel):
    model: str
    pages: list[OCRPage]
    usage_info: UsageInfo
    document_annotation: str | None = None


class FileObject(BaseModel):
    id: str
    object: Literal["file"] = "file"
    bytes: int
    created_at: int
    filename: str
    purpose: str
    sample_type: str = "ocr_input"
    source: str = "upload"
    mimetype: str | None = None
    num_lines: int | None = None
    deleted: bool = False


class SignedURL(BaseModel):
    url: str


class DeletedFile(BaseModel):
    id: str
    object: Literal["file"] = "file"
    deleted: bool
