from __future__ import annotations

import uvicorn

from katdocextract.config import get_settings


def main() -> None:
    settings = get_settings()
    # One process on purpose: the file store lives in RAM and must be shared by all requests.
    # CPU-bound work is moved to worker processes by the pipeline, not by uvicorn.
    uvicorn.run(
        "katdocextract.app:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        workers=1,
        access_log=False,
        log_config=None,
    )


if __name__ == "__main__":
    main()
