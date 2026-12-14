"""Volatile in-memory file store with TTL and a hard total size cap. Nothing touches disk."""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from dataclasses import dataclass

from katdocextract.errors import ApiError, not_found
from katdocextract.logging import log


@dataclass(frozen=True)
class StoredFile:
    id: str
    data: bytes
    filename: str  # kept in RAM for the metadata response only; never logged
    declared_mime: str
    purpose: str
    created_at: int
    expires_at: float

    @property
    def size(self) -> int:
        return len(self.data)


class FileStore:
    def __init__(self, ttl_s: int, max_total_bytes: int) -> None:
        self.ttl_s = ttl_s
        self.max_total_bytes = max_total_bytes
        self._files: dict[str, StoredFile] = {}
        self._total = 0
        self.expired_total = 0
        self._task: asyncio.Task[None] | None = None

    @property
    def file_count(self) -> int:
        return len(self._files)

    @property
    def total_bytes(self) -> int:
        return self._total

    def put(self, data: bytes, filename: str, declared_mime: str, purpose: str) -> StoredFile:
        self.sweep()
        if self._total + len(data) > self.max_total_bytes:
            raise ApiError(429, "overload", "File store is full. Retry later.")
        now = time.time()
        stored = StoredFile(uuid.uuid4().hex, data, filename, declared_mime, purpose, int(now), now + self.ttl_s)
        self._files[stored.id] = stored
        self._total += stored.size
        return stored

    def get(self, file_id: str) -> StoredFile:
        stored = self._files.get(file_id)
        if stored is None:
            raise not_found()
        if stored.expires_at < time.time():
            self._remove(file_id)
            self.expired_total += 1
            raise not_found()
        return stored

    def delete(self, file_id: str) -> bool:
        return self._remove(file_id)

    def _remove(self, file_id: str) -> bool:
        stored = self._files.pop(file_id, None)
        if stored is None:
            return False
        self._total -= stored.size
        return True

    def sweep(self) -> int:
        now = time.time()
        expired = [fid for fid, f in self._files.items() if f.expires_at < now]
        for fid in expired:
            self._remove(fid)
        self.expired_total += len(expired)
        return len(expired)

    async def _run(self, interval_s: float) -> None:
        while True:
            await asyncio.sleep(interval_s)
            removed = self.sweep()
            if removed:
                log.info("filestore_expired", extra={"files": removed})

    def start(self, interval_s: float = 30.0) -> None:
        self._task = asyncio.create_task(self._run(min(interval_s, self.ttl_s)))

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        self._files.clear()
        self._total = 0
