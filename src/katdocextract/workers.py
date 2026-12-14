"""Process pool for CPU-bound extraction, so the event loop only does I/O."""

from __future__ import annotations

import asyncio
import multiprocessing
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from functools import partial
from typing import Any

from katdocextract.errors import ApiError
from katdocextract.logging import log


def _init_worker(pdf_options: Any) -> None:
    import logging

    # Workers stay quiet: third-party libraries may log samples of what they parse.
    logging.getLogger().setLevel(logging.ERROR)
    from katdocextract.pipeline import office, pdf_worker

    office.warm_up()
    if pdf_options is not None:
        pdf_worker.warm_up(pdf_options)  # loads the layout and table models


def _noop() -> bool:
    return True


class WorkerPool:
    """`workers=0` runs jobs in threads of the main process (tests, debugging)."""

    def __init__(self, name: str, workers: int, max_queue: int, pdf_options: Any = None) -> None:
        self.pdf_options = pdf_options
        self.name = name
        self.workers = workers
        self.max_queue = max_queue
        self.busy = 0
        self.waiting = 0
        self.restarts = 0
        self.ready = False
        self._slots = asyncio.Semaphore(max(workers, 1))
        self._executor: ProcessPoolExecutor | None = None

    def _spawn(self) -> None:
        if self.workers > 0:
            ctx = multiprocessing.get_context("spawn")
            self._executor = ProcessPoolExecutor(
                self.workers, mp_context=ctx, initializer=_init_worker, initargs=(self.pdf_options,)
            )

    async def start(self) -> None:
        self._spawn()
        loop = asyncio.get_running_loop()
        if self._executor is not None:
            # Touch every worker once so models and imports are loaded before the first request.
            await asyncio.gather(*(loop.run_in_executor(self._executor, _noop) for _ in range(self.workers)))
        else:
            await asyncio.to_thread(_init_worker_inline)
        self.ready = True
        log.info("pool_ready", extra={"pool": self.name, "workers": self.workers})

    async def stop(self) -> None:
        self.ready = False
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None

    async def run[T](self, fn: Callable[..., T], *args: Any) -> T:
        if self.waiting >= self.max_queue:
            raise ApiError(429, "overload", "The service is overloaded. Retry later.")
        self.waiting += 1
        try:
            await self._slots.acquire()
        finally:
            self.waiting -= 1
        self.busy += 1
        try:
            if self._executor is None:
                return await asyncio.to_thread(fn, *args)
            try:
                return await asyncio.get_running_loop().run_in_executor(self._executor, partial(fn, *args))
            except BrokenProcessPool:
                # A worker died (crash, OOM kill). Replace the pool; this one request fails.
                self.restarts += 1
                log.error("pool_restarted", extra={"pool": self.name, "reason": "crash"})
                self._executor.shutdown(wait=False, cancel_futures=True)
                self._spawn()
                raise ApiError(500, "worker_crash", "Processing failed unexpectedly. Retry the request.") from None
        finally:
            self.busy -= 1
            self._slots.release()


def _init_worker_inline() -> None:
    from katdocextract.pipeline import office

    office.warm_up()
