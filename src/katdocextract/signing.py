"""HMAC-signed, expiring links to files in the volatile store."""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from urllib.parse import parse_qs, urlsplit

# Every prefix under which the files API is mounted (LibreChat appends /files to its baseURL,
# which may itself end in /ocr).
FILES_PREFIXES = ("/v1", "", "/v1/ocr", "/ocr")
_CONTENT_PATH = re.compile(r"^(?:/v1|/v1/ocr|/ocr)?/files/([0-9a-f]{32})/content$")


class Signer:
    def __init__(self, secret: bytes, public_path: str = "") -> None:
        self._secret = secret
        self._public_path = public_path  # e.g. "/katdoc" when served under a path behind a proxy

    def sign(self, file_id: str, expires_at: int) -> str:
        return hmac.new(self._secret, f"{file_id}:{expires_at}".encode(), hashlib.sha256).hexdigest()

    def verify(self, file_id: str, expires_at: int, signature: str, now: float | None = None) -> bool:
        valid = hmac.compare_digest(self.sign(file_id, expires_at), signature)
        return valid and expires_at >= (time.time() if now is None else now)

    def query(self, file_id: str, expires_at: int) -> str:
        return f"expires={expires_at}&sig={self.sign(file_id, expires_at)}"

    def resolve_own_url(self, url: str) -> str | None:
        """Return the file id if `url` is one of our own signed content links, else None.

        Only path and query are inspected; the URL is never fetched.
        """
        parts = urlsplit(url)
        path = parts.path
        if self._public_path and path.startswith(self._public_path + "/"):
            path = path[len(self._public_path) :]
        match = _CONTENT_PATH.match(path)
        if parts.scheme not in ("http", "https") or not match:
            return None
        query = parse_qs(parts.query)
        try:
            expires_at = int(query["expires"][0])
            signature = query["sig"][0]
        except (KeyError, IndexError, ValueError):
            return None
        return match.group(1) if self.verify(match.group(1), expires_at, signature) else None
