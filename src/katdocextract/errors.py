from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(Exception):
    """An error that is safe to show to the client.

    `detail` must never contain document content or file names. `reason` is a fixed enum-like
    value, also used as a metric label.
    """

    def __init__(self, status: int, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.reason = reason
        self.detail = detail


def bad_request(detail: str, reason: str = "bad_request") -> ApiError:
    return ApiError(400, reason, detail)


def unauthorized() -> ApiError:
    return ApiError(401, "auth", "Missing or invalid API key.")


def not_found(detail: str = "File not found.") -> ApiError:
    return ApiError(404, "not_found", detail)


def too_large(detail: str) -> ApiError:
    return ApiError(413, "too_large", detail)


def unsupported_type(detail: str) -> ApiError:
    return ApiError(415, "unsupported_type", detail)


def unprocessable(detail: str, reason: str = "invalid_document") -> ApiError:
    return ApiError(422, reason, detail)


def _body(status: int, reason: str, detail: str) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse(
        {"detail": detail, "error": {"code": reason, "message": detail}}, status_code=status, headers=headers
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _body(exc.status, exc.reason, exc.detail)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default handler echoes the offending input, which may be a whole document.
        # Report field locations only.
        fields = sorted({".".join(str(p) for p in e["loc"][1:]) or str(e["loc"][0]) for e in exc.errors()})
        return _body(400, "bad_request", "Invalid request. Problem fields: " + ", ".join(fields))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        reason = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _body(
            exc.status_code,
            reason,
            {404: "Not found.", 405: "Method not allowed."}.get(exc.status_code, "Error."),
        )

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        # The exception text may quote document content, so it is neither returned nor logged here;
        # the request middleware logs the exception class only.
        return _body(500, "internal", "Internal error.")
