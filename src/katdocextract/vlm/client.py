"""Minimal client for an OpenAI-compatible chat completions endpoint (LiteLLM, vLLM, llama.cpp).

This is the only place in the service that opens an outgoing connection.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

import httpx2 as httpx

from katdocextract.config import Settings
from katdocextract.logging import log
from katdocextract.vlm.profiles import Profile


class VlmError(Exception):
    """A VLM call failed for good. `reason` is one of a fixed set; no response text is kept."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Completion:
    text: str
    finish_reason: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0


def _classify(status: int) -> str:
    if status == 429:
        return "http_429"
    return "http_5xx" if status >= 500 else "http_4xx"


class VlmClient:
    def __init__(self, settings: Settings, profile: Profile, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.profile = profile
        self.base_url = settings.vlm_base_url.rstrip("/")
        self.max_retries = settings.vlm_max_retries
        self.backoff_s = settings.vlm_retry_backoff_s
        self.concurrency = settings.vlm_concurrency
        self.inflight = 0
        self.waiting = 0
        self.requests: Counter[str] = Counter()  # by status
        self.retries: Counter[str] = Counter()  # by reason
        self.tokens: Counter[str] = Counter()  # prompt / completion / reasoning
        self._slots = asyncio.Semaphore(settings.vlm_concurrency)
        self._ready: tuple[float, bool] = (0.0, False)
        headers = {"Authorization": f"Bearer {settings.vlm_api_key}"} if settings.vlm_api_key else {}
        self._http = httpx.AsyncClient(
            headers=headers,
            timeout=httpx.Timeout(settings.vlm_timeout_s, connect=min(10.0, settings.vlm_timeout_s)),
            limits=httpx.Limits(max_connections=settings.vlm_concurrency * 2),
            transport=transport,
            trust_env=False,  # no implicit proxies: the endpoint is the only destination
        )

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.profile.model)

    async def aclose(self) -> None:
        await self._http.aclose()

    def _payload(self, image_url: str, prompt: str | None, max_tokens: int | None) -> dict[str, Any]:
        p = self.profile
        messages: list[dict[str, Any]] = []
        if p.system_prompt and prompt is None:
            messages.append({"role": "system", "content": p.system_prompt})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": image_url}},
                    {"type": "text", "text": prompt or p.page_prompt},
                ],
            }
        )
        payload: dict[str, Any] = {
            "model": p.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens or p.max_tokens,
        }
        if p.reasoning_effort:
            payload["reasoning_effort"] = p.reasoning_effort  # top-level, e.g. "none" to disable thinking
        payload.update(p.extra_body)
        return payload

    async def complete(
        self,
        image_url: str,
        request_slots: asyncio.Semaphore | None = None,
        prompt: str | None = None,
        max_tokens: int | None = None,
    ) -> Completion:
        """One call, with retries on 429/5xx/timeouts. Raises VlmError.

        Without `prompt` this is a transcription with the profile's prompts; with it, a short
        question about the image (no system prompt).
        """
        payload = self._payload(image_url, prompt, max_tokens)
        if request_slots is not None:
            await request_slots.acquire()
        try:
            self.waiting += 1
            queued = time.perf_counter()
            try:
                await self._slots.acquire()
            finally:
                self.waiting -= 1
            self.inflight += 1
            try:
                return await self._with_retries(payload, time.perf_counter() - queued)
            finally:
                self.inflight -= 1
                self._slots.release()
        finally:
            if request_slots is not None:
                request_slots.release()

    async def _with_retries(self, payload: dict[str, Any], queue_wait_s: float) -> Completion:
        reason = "connection_error"
        for attempt in range(self.max_retries + 1):
            if attempt:
                self.retries[reason] += 1
                await asyncio.sleep(self.backoff_s * (3 ** (attempt - 1)) * (1 + random.random() / 4))  # noqa: S311
            started = time.perf_counter()
            try:
                response = await self._http.post(f"{self.base_url}/chat/completions", json=payload)
            except httpx.TimeoutException:
                reason = "timeout"
            except httpx.TransportError:
                reason = "connection_error"
            else:
                if response.status_code == 200:
                    completion = self._parse(response)
                    self.requests["ok"] += 1
                    log.debug(
                        "vlm_call",
                        extra={
                            "duration_ms": int((time.perf_counter() - started) * 1000),
                            "queue_wait_ms": int(queue_wait_s * 1000),
                            "completion_tokens": completion.completion_tokens,
                            "finish_reason": completion.finish_reason,
                        },
                    )
                    return completion
                reason = _classify(response.status_code)
                if reason == "http_4xx":  # our request is wrong; retrying cannot help
                    self.requests[reason] += 1
                    log.error("vlm_failed", extra={"reason": reason, "status": response.status_code})
                    raise VlmError(reason)
            self.requests[reason] += 1
        log.error("vlm_failed", extra={"reason": reason, "attempts": self.max_retries + 1})
        raise VlmError(reason)

    def _parse(self, response: httpx.Response) -> Completion:
        try:
            body = response.json()
            choice = body["choices"][0]
            # `reasoning_content` is ignored on purpose: only the answer is used.
            text = choice["message"].get("content") or ""
            if isinstance(text, list):  # some servers return content parts
                text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
            usage = body.get("usage") or {}
            details = usage.get("completion_tokens_details") or {}
            completion = Completion(
                text=text,
                finish_reason=str(choice.get("finish_reason") or ""),
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                reasoning_tokens=int(details.get("reasoning_tokens") or 0),
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            self.requests["bad_response"] += 1
            raise VlmError("bad_response") from None
        self.tokens["prompt"] += completion.prompt_tokens
        self.tokens["completion"] += completion.completion_tokens
        self.tokens["reasoning"] += completion.reasoning_tokens
        if completion.reasoning_tokens:
            # OCR must run without thinking; this points at a misconfigured reasoning_effort.
            log.warning("vlm_reasoning_tokens", extra={"reasoning_tokens": completion.reasoning_tokens})
        return completion

    async def check(self, max_age_s: float = 30.0) -> bool:
        """Is the endpoint reachable? Cached so readiness probes do not hammer it."""
        checked_at, ok = self._ready
        if time.monotonic() - checked_at < max_age_s and checked_at:
            return ok
        try:
            response = await self._http.get(f"{self.base_url}/models", timeout=5.0)
            ok = response.status_code == 200
        except httpx.HTTPError:
            ok = False
        self._ready = (time.monotonic(), ok)
        return ok
