"""Raster images embedded in a document: transcribe them and put the text where the image was."""

from __future__ import annotations

import asyncio
import hashlib
import io
import re

from PIL import Image

from katdocextract.pipeline.office import IMAGE_TOKEN_RE, EmbeddedImage
from katdocextract.services import Services
from katdocextract.vlm.client import VlmError
from katdocextract.vlm.ocr import Transcription

IMAGE_NOT_TRANSCRIBED = "[Bild: Text nicht transkribiert]"

# One transcription per distinct image and request: a letterhead logo repeats on every page.
ImageCache = dict[bytes, "asyncio.Future[Transcription]"]


async def resolve(
    pages: list[tuple[str, list[str]]],
    images: dict[int, EmbeddedImage],
    services: Services,
    slots: asyncio.Semaphore,
    cache: ImageCache | None = None,
) -> list[tuple[str, list[str], bool]]:
    """Replace the image tokens in `pages` (markdown, warnings). Returns (markdown, warnings, used_vlm)."""
    cache = cache if cache is not None else {}
    texts: dict[int, str] = {}
    problems: dict[int, str] = {}

    async def transcribe(embedded: EmbeddedImage) -> Transcription:
        image = await asyncio.to_thread(lambda: Image.open(io.BytesIO(embedded.png)).convert("RGB"))
        return await services.transcriber.transcribe(image, False, slots)

    async def read(index: int) -> None:
        if not services.vlm.configured:
            problems[index] = "embedded_image_not_transcribed"
            return
        embedded = images[index]
        key = hashlib.sha256(embedded.png).digest()
        if key not in cache:
            cache[key] = asyncio.ensure_future(transcribe(embedded))
        try:
            transcription = await asyncio.shield(cache[key])
        except VlmError as exc:
            problems[index] = f"embedded_image_failed:{exc.reason}"
            return
        texts[index] = transcription.text
        if transcription.warnings:
            problems[index] = "embedded_image:" + ",".join(transcription.warnings)

    await asyncio.gather(*(read(i) for i in images))

    out = []
    for markdown, page_warnings in pages:
        warnings = list(page_warnings)
        used_vlm = False

        def replace(match: re.Match[str], warnings: list[str] = warnings) -> str:
            nonlocal used_vlm
            index = int(match.group(1))
            if index not in images:
                return ""  # small image (logo, icon) or pure vector graphic: skipped
            if index in problems and problems[index] not in warnings:
                warnings.append(problems[index])
            if index in texts:
                used_vlm = True
                return texts[index]  # may be empty: a picture without text
            return IMAGE_NOT_TRANSCRIBED

        text = IMAGE_TOKEN_RE.sub(replace, markdown)
        text = "\n\n".join(part for part in (p.strip("\n") for p in text.split("\n\n")) if part.strip())
        out.append((text, warnings, used_vlm))
    return out
