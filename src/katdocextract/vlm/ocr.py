"""Transcribe one image with the VLM, including output checks, retries and tiling."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from PIL import Image

from katdocextract import imaging
from katdocextract.logging import log
from katdocextract.vlm.client import VlmClient, VlmError
from katdocextract.vlm.output import INCOMPLETE_MARKER, clean, find_loop, join_tiles


@dataclass
class Transcription:
    text: str
    warnings: list[str] = field(default_factory=list)
    calls: int = 0


class Transcriber:
    def __init__(self, client: VlmClient) -> None:
        self.client = client
        self.quality_events: dict[str, int] = {}

    def count_event(self, reason: str, index: int | None) -> None:
        self._event(reason, index)

    async def upright(
        self, image: Image.Image, request_slots: asyncio.Semaphore | None = None, index: int | None = None
    ) -> Image.Image:
        """Turn a scan the right way up. Asks the model which of four rotations is readable.

        Any doubt (no answer, unreachable model) leaves the image as it is.
        """
        prompt = self.client.profile.orientation_prompt
        if not prompt or not await asyncio.to_thread(imaging.has_content, image):
            return image
        url = await asyncio.to_thread(lambda: imaging.to_data_url(imaging.orientation_sheet(image), False))
        try:
            completion = await self.client.complete(url, request_slots, prompt=prompt, max_tokens=4)
        except VlmError:
            return image
        answer = clean(completion.text).strip().upper()[:1]
        if answer not in imaging.SHEET_LABELS:
            self._event("orientation_unknown", index)
            return image
        angle = imaging.SHEET_ANGLES[imaging.SHEET_LABELS.index(answer)]
        if not angle:
            return image
        self._event("page_rotated", index)
        return await asyncio.to_thread(lambda: image.rotate(-angle, expand=True))

    async def describe(self, image: Image.Image, request_slots: asyncio.Semaphore | None = None) -> str:
        """A short description of a picture without text, or "" when descriptions are off or fail."""
        profile = self.client.profile
        if not profile.describe_prompt or not await asyncio.to_thread(imaging.has_content, image):
            return ""
        url = await asyncio.to_thread(lambda: imaging.to_data_url(imaging.fit(image, profile.max_image_edge_px), True))
        try:
            completion = await self.client.complete(url, request_slots, prompt=profile.describe_prompt, max_tokens=300)
        except VlmError:
            return ""
        return " ".join(clean(completion.text).split())

    def _event(self, reason: str, index: int | None) -> None:
        self.quality_events[reason] = self.quality_events.get(reason, 0) + 1
        log.warning("quality_event", extra={"reason": reason, "page": index})

    async def transcribe(
        self,
        image: Image.Image,
        photo: bool = False,
        request_slots: asyncio.Semaphore | None = None,
        index: int | None = None,
    ) -> Transcription:
        """Raises VlmError when the model cannot be reached; quality problems become warnings."""
        parts = await asyncio.gather(
            *(
                self._tile(tile, photo, request_slots, index, depth=0)
                for tile in imaging.tiles(image, max_edge=self.client.profile.max_image_edge_px)
            )
        )
        warnings: list[str] = []
        for part in parts:
            warnings.extend(w for w in part.warnings if w not in warnings)
        result = Transcription(join_tiles([p.text for p in parts]), warnings, sum(p.calls for p in parts))
        if not result.text and not result.warnings:
            # No text in the picture. Text always wins over a description; this is only for pure figures.
            description = await self.describe(image, request_slots)
            if description:
                result.text = f"> **Abbildung:** {description}"
        return result

    async def _call(self, image: Image.Image, photo: bool, slots: asyncio.Semaphore | None) -> tuple[str, bool, bool]:
        """Returns (cleaned text, truncated, silent). `silent`: the raw answer was empty, as opposed
        to the model stating that the image has no text."""
        profile = self.client.profile
        url = await asyncio.to_thread(lambda: imaging.to_data_url(imaging.fit(image, profile.max_image_edge_px), photo))
        completion = await self.client.complete(url, slots)
        text = clean(completion.text, profile.strip_patterns)
        return text, completion.finish_reason == "length", not completion.text.strip()

    async def _tile(
        self, image: Image.Image, photo: bool, slots: asyncio.Semaphore | None, index: int | None, depth: int
    ) -> Transcription:
        blank = not await asyncio.to_thread(imaging.has_content, image)
        if blank:
            # A blank page needs no model, and models tend to describe emptiness instead of staying silent.
            return Transcription("", [], 0)
        text, truncated, completion_was_silent = await self._call(image, photo, slots)
        calls = 1

        loop_at = find_loop(text, truncated)
        if loop_at is not None:
            self._event("repetition_loop", index)
            if depth == 0:
                # Second attempt with more detail: two overlapping halves, each at full resolution.
                halves = await asyncio.gather(
                    *(self._tile(h, photo, slots, index, depth=1) for h in imaging.tiles(image, force=2))
                )
                warnings = ["retried_as_tiles"]
                for half in halves:
                    warnings.extend(w for w in half.warnings if w not in warnings)
                return Transcription(
                    join_tiles([h.text for h in halves]), warnings, calls + sum(h.calls for h in halves)
                )
            return Transcription(f"{text[:loop_at].rstrip()}\n\n{INCOMPLETE_MARKER}", ["repetition_loop"], calls)

        if truncated:
            self._event("truncated", index)
            return Transcription(f"{text}\n\n{INCOMPLETE_MARKER}", ["truncated"], calls)

        if not text and depth == 0 and completion_was_silent:
            text, truncated, _ = await self._call(image, photo, slots)
            calls += 1
            if not text:
                self._event("empty_output", index)
                return Transcription("", ["empty_output"], calls)
            if find_loop(text, truncated) is not None or truncated:
                self._event("truncated", index)
                cut = find_loop(text, truncated)
                text = text[:cut].rstrip() if cut is not None else text
                return Transcription(f"{text}\n\n{INCOMPLETE_MARKER}", ["truncated"], calls)
        return Transcription(text, [], calls)
