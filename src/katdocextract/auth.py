from __future__ import annotations

import hmac

from fastapi import Request

from katdocextract.errors import unauthorized


def check_key(presented: str, allowed: frozenset[str]) -> bool:
    """Compare against every key without short-circuiting, each in constant time."""
    ok = False
    p = presented.encode()
    for key in allowed:
        ok |= hmac.compare_digest(p, key.encode())
    return ok


async def require_api_key(request: Request) -> None:
    allowed: frozenset[str] = request.app.state.api_keys
    if not allowed:  # only possible with ALLOW_NO_AUTH=true
        return
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token or not check_key(token.strip(), allowed):
        raise unauthorized()
