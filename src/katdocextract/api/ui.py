"""Optional test page (ENABLE_UI=true): upload one document, see the Markdown.

Static files only. The page talks to the normal API with the API key the user types in; nothing is
stored, neither in the browser nor on the server. All addresses are relative, so the page works
under a path prefix behind a reverse proxy.
"""

from __future__ import annotations

from importlib import resources

from fastapi import APIRouter
from fastapi.responses import Response

from katdocextract.errors import not_found

router = APIRouter()

_FILES = {"index.html": "text/html", "app.js": "text/javascript", "app.css": "text/css"}
_HEADERS = {
    # No inline scripts, no third-party resources, no framing.
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def _serve(name: str) -> Response:
    if name not in _FILES:
        raise not_found("Not found.")
    body = resources.files("katdocextract.ui").joinpath(name).read_bytes()
    return Response(body, media_type=f"{_FILES[name]}; charset=utf-8", headers=_HEADERS)


@router.get("/ui", include_in_schema=False)
async def page() -> Response:
    return _serve("index.html")


@router.get("/ui/{name}", include_in_schema=False)
async def asset(name: str) -> Response:
    return _serve(name)
