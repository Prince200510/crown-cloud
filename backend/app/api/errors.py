"""RFC 7807 application/problem+json error types and FastAPI exception handlers."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.storage.names import InvalidNameError
from app.storage.transfers import TransferError

STATUS_TITLES: dict[int, str] = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    412: "Precondition Failed",
    413: "Payload Too Large",
    415: "Unsupported Media Type",
    416: "Range Not Satisfiable",
    422: "Unprocessable Entity",
    429: "Too Many Requests",
    500: "Internal Server Error",
    503: "Service Unavailable",
    507: "Insufficient Storage",
}


class ProblemError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        detail: str,
        *,
        errors: list[dict[str, str]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.errors = errors
        self.headers = headers or {}


def get_request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if isinstance(rid, str) and rid:
        return rid
    rid = str(uuid.uuid4())
    request.state.request_id = rid
    return rid


def problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    detail: str,
    errors: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    rid = get_request_id(request)
    body: dict[str, Any] = {
        "type": f"urn:crowncloud:error:{code}",
        "title": STATUS_TITLES.get(status, "Error"),
        "status": status,
        "code": code,
        "detail": detail,
        "request_id": rid,
    }
    if errors:
        body["errors"] = errors
    resp_headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "X-Request-Id": rid,
        **(headers or {}),
    }
    return JSONResponse(status_code=status, content=body, media_type="application/problem+json", headers=resp_headers)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ProblemError)
    async def _handle_problem(request: Request, exc: ProblemError) -> JSONResponse:
        return problem_response(
            request,
            status=exc.status,
            code=exc.code,
            detail=exc.detail,
            errors=exc.errors,
            headers=exc.headers,
        )

    @app.exception_handler(TransferError)
    async def _handle_transfer(request: Request, exc: TransferError) -> JSONResponse:
        return problem_response(request, status=exc.status_code, code=exc.code, detail=exc.detail)

    @app.exception_handler(InvalidNameError)
    async def _handle_invalid_name(request: Request, exc: InvalidNameError) -> JSONResponse:
        return problem_response(
            request,
            status=422,
            code="validation_error",
            detail="One or more fields failed validation.",
            errors=[{"field": "name", "code": exc.code, "message": exc.message}],
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        field_errors: list[dict[str, str]] = []
        for err in exc.errors()[:20]:
            loc = ".".join(str(p) for p in err.get("loc", []) if p != "body") or "request"
            field_errors.append(
                {
                    "field": loc,
                    "code": str(err.get("type", "invalid")),
                    "message": str(err.get("msg", "Invalid value")),
                }
            )
        return problem_response(
            request,
            status=422,
            code="validation_error",
            detail="One or more fields failed validation.",
            errors=field_errors,
        )

    @app.exception_handler(IntegrityError)
    async def _handle_integrity(request: Request, exc: IntegrityError) -> JSONResponse:
        msg = str(exc.orig).lower() if exc.orig else str(exc).lower()
        if "last active admin" in msg:
            return problem_response(
                request,
                status=409,
                code="last_active_admin",
                detail="Cannot disable, demote, or delete the last active administrator.",
            )
        if "unique" in msg or "name_key" in msg or "email_key" in msg:
            return problem_response(
                request,
                status=409,
                code="conflict",
                detail="The requested operation conflicts with an existing resource.",
            )
        return problem_response(
            request,
            status=409,
            code="constraint_conflict",
            detail="The requested operation violates a data integrity constraint.",
        )

    @app.exception_handler(OperationalError)
    async def _handle_db_operational(request: Request, _exc: OperationalError) -> JSONResponse:
        return problem_response(
            request,
            status=503,
            code="service_unavailable",
            detail="Service is temporarily unavailable.",
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exc(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code_map = {
            401: "unauthorized",
            403: "forbidden",
            404: "not_found",
            405: "method_not_allowed",
            415: "unsupported_media_type",
        }
        return problem_response(
            request,
            status=exc.status_code,
            code=code_map.get(exc.status_code, "http_error"),
            detail=str(exc.detail) if exc.status_code < 500 else "Service is temporarily unavailable.",
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, _exc: Exception) -> JSONResponse:
        # Never expose internal tracebacks, secrets, or Windows filesystem paths
        return problem_response(
            request,
            status=503,
            code="service_unavailable",
            detail="Service is temporarily unavailable.",
        )
