"""RFC 9457 Problem Details error schemas, domain exceptions, and global handlers."""

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.logging import get_logger, request_id_ctx

logger = get_logger(__name__)

PROBLEM_JSON_MEDIA_TYPE = "application/problem+json"


class ProblemDetails(BaseModel):
    """RFC 9457 Problem Details payload."""

    type: str = Field(default="about:blank")
    title: str
    status: int
    detail: str
    instance: str
    request_id: str | None = None
    errors: list[dict[str, Any]] | None = None


class KishaanError(Exception):
    """Base domain/application error mapped cleanly to RFC 9457 responses."""

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    error_type: str = "https://kishaan.in/problems/internal-error"
    title: str = "Internal Server Error"

    def __init__(
        self,
        detail: str,
        *,
        extra_errors: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.extra_errors = extra_errors
        self.headers = headers


class DomainValidationError(KishaanError):
    """Raised when domain business rules or state transitions fail."""

    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
    error_type = "https://kishaan.in/problems/domain-validation"
    title = "Domain Validation Failed"


class UnsupportedUnitError(DomainValidationError):
    """Raised when an unrecognized or un-scoped local land unit is requested."""

    error_type = "https://kishaan.in/problems/unsupported-land-unit"
    title = "Unsupported Land Measurement Unit"


class NotFoundError(KishaanError):
    """Raised when a requested resource does not exist."""

    status_code = status.HTTP_404_NOT_FOUND
    error_type = "https://kishaan.in/problems/not-found"
    title = "Resource Not Found"


class ConflictError(KishaanError):
    """Raised on duplicate or conflicting state mutations."""

    status_code = status.HTTP_409_CONFLICT
    error_type = "https://kishaan.in/problems/conflict"
    title = "Resource Conflict"


class UnauthorizedError(KishaanError):
    """Raised when authentication is missing or invalid."""

    status_code = status.HTTP_401_UNAUTHORIZED
    error_type = "https://kishaan.in/problems/unauthorized"
    title = "Unauthorized"


class ForbiddenError(KishaanError):
    """Raised when an authenticated actor lacks RBAC/ABAC permission."""

    status_code = status.HTTP_403_FORBIDDEN
    error_type = "https://kishaan.in/problems/forbidden"
    title = "Forbidden"


class TooManyRequestsError(KishaanError):
    """Raised when rate limits, cooldowns, or OTP lockouts are exceeded."""

    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    error_type = "https://kishaan.in/problems/too-many-requests"
    title = "Too Many Requests"


class ExternalServiceUnavailableError(KishaanError):
    """Raised when a downstream dependency (ML, MSG91, Redis, storage) is unavailable."""

    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    error_type = "https://kishaan.in/problems/service-unavailable"
    title = "Downstream Service Unavailable"


class GoneError(KishaanError):
    """Raised when a temporary resource or upload authorization session has expired."""

    status_code = status.HTTP_410_GONE
    error_type = "https://kishaan.in/problems/resource-gone"
    title = "Resource Expired or Gone"


def _problem_response(
    problem: ProblemDetails, *, headers: dict[str, str] | None = None
) -> JSONResponse:
    return JSONResponse(
        status_code=problem.status,
        content=problem.model_dump(exclude_none=True),
        media_type=PROBLEM_JSON_MEDIA_TYPE,
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach global RFC 9457 exception handlers to the FastAPI app."""

    @app.exception_handler(KishaanError)
    async def handle_kishaan_error(request: Request, exc: KishaanError) -> JSONResponse:
        problem = ProblemDetails(
            type=exc.error_type,
            title=exc.title,
            status=exc.status_code,
            detail=exc.detail,
            instance=str(request.url.path),
            request_id=request_id_ctx.get(),
            errors=exc.extra_errors,
        )
        return _problem_response(problem, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized_errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": err.get("msg", "Invalid input"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        problem = ProblemDetails(
            type="https://kishaan.in/problems/request-validation",
            title="Request Validation Failed",
            status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="One or more request parameters failed validation.",
            instance=str(request.url.path),
            request_id=request_id_ctx.get(),
            errors=sanitized_errors,
        )
        return _problem_response(problem)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled_exception", path=str(request.url.path), exc_info=exc)
        problem = ProblemDetails(
            type="https://kishaan.in/problems/internal-error",
            title="Internal Server Error",
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An unexpected internal error occurred.",
            instance=str(request.url.path),
            request_id=request_id_ctx.get(),
        )
        return _problem_response(problem)
