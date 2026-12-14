"""Deterministic stand-in for the VLM endpoint: scripted answers, failures, timeouts and loops."""

from __future__ import annotations

import base64
import io
import json
from collections.abc import Callable
from typing import Any

import httpx2 as httpx
from PIL import Image

Reply = httpx.Response | Exception | str


def completion(text: str, finish_reason: str = "stop", reasoning_tokens: int = 0) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {"index": 0, "finish_reason": finish_reason, "message": {"role": "assistant", "content": text}}
            ],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
            },
        },
    )


class MockVlm(httpx.AsyncBaseTransport):
    """`script(call_number, image, payload)` returns text, a Response, or raises/returns an exception."""

    def __init__(self, script: Callable[[int, Image.Image, dict[str, Any]], Reply] | str = "TRANSKRIPT") -> None:
        self.script = script
        self.payloads: list[dict[str, Any]] = []
        self.images: list[Image.Image] = []
        self.inflight = 0
        self.max_inflight = 0
        self.models_ok = True
        self.orientation: Callable[[Image.Image], str] | str = "A"  # answer to "which field is upright?"
        self.orientation_calls = 0
        self.delay = 0.01
        self.description = "Ein Balkendiagramm mit vier Balken."
        self.describe_calls = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200 if self.models_ok else 503, json={"data": []})
        payload = json.loads(request.content)
        url = payload["messages"][-1]["content"][0]["image_url"]["url"]
        image = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
        prompt = payload["messages"][-1]["content"][1]["text"]
        if "Beschreibe sachlich" in prompt:
            self.describe_calls += 1
            return completion(self.description)
        if "viermal" in prompt:
            self.orientation_calls += 1
            return completion(self.orientation if isinstance(self.orientation, str) else self.orientation(image))
        self.payloads.append(payload)
        self.images.append(image)
        number = len(self.payloads)
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        try:
            import asyncio

            await asyncio.sleep(self.delay)
            reply = self.script if isinstance(self.script, str) else self.script(number, image, payload)
        finally:
            self.inflight -= 1
        if isinstance(reply, Exception):
            raise reply
        return completion(reply) if isinstance(reply, str) else reply
