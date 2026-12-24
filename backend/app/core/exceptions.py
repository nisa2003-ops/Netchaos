"""Application exception hierarchy and FastAPI exception handlers."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger, get_request_id
from app.schemas.common import ErrorDetail, ErrorResponse

logger = get_logger(__name__)


class AppError(Exception):
    """Base application exception rendered as a structured JSON error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        error_code: str = "internal_error",
        details: Any | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        self.details = details


class ReadinessError(AppError):
    """Raised when one or more application readiness checks fail."""

    def __init__(self, message: str = "Service is not ready", details: Any | None = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="service_unavailable",
            details=details,
        )


class BadRequestError(AppError):
    """Raised when a client request violates domain rules."""

    def __init__(
        self,
        message: str = "Invalid request.",
        *,
        error_code: str = "bad_request",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=error_code,
            details=details,
        )


class NotFoundError(AppError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str = "Resource not found.", details: Any | None = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="not_found",
            details=details,
        )


class ConflictError(AppError):
    """Raised when an operation conflicts with the current resource state."""

    def __init__(
        self,
        message: str = "Operation conflicts with current resource state.",
        *,
        error_code: str = "conflict",
        details: Any | None = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_409_CONFLICT,
            error_code=error_code,
            details=details,
        )


class InvalidStateTransitionError(ConflictError):
    """Raised when an experiment lifecycle transition is disallowed."""

    def __init__(self, message: str, details: Any | None = None) -> None:
        super().__init__(
            message,
            error_code="invalid_state_transition",
            details=details,
        )


class TargetNotAllowedError(AppError):
    """Raised when an experiment targets an external or non-allowlisted workload."""

    def __init__(self, message: str, details: Any | None = None) -> None:
        super().__init__(
            message,
            status_code=status.HTTP_403_FORBIDDEN,
            error_code="target_not_allowed",
            details=details,
        )


def _resolve_request_id(request: Request) -> str | None:
    return get_request_id() or getattr(request.state, "request_id", None)


def _sanitize_validation_errors(errors: Any) -> Any:
    """Ensure Pydantic validation error payloads (including ctx errors) are JSON-safe."""
    return jsonable_encoder(errors, custom_encoder={Exception: str})


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str | None = None,
    details: Any | None = None,
) -> JSONResponse:
    safe_details = _sanitize_validation_errors(details) if details is not None else None
    payload = ErrorResponse(
        error=ErrorDetail(
            code=code,
            message=message,
            details=safe_details,
            request_id=request_id,
        )
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    logger.warning(
        "Application error handled",
        extra={
            "error_code": exc.error_code,
            "status_code": exc.status_code,
            "path": request.url.path,
            "method": request.method,
        },
    )
    return _error_response(
        status_code=exc.status_code,
        code=exc.error_code,
        message=exc.message,
        request_id=_resolve_request_id(request),
        details=exc.details,
    )


async def _handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    logger.warning(
        "HTTP exception handled",
        extra={
            "status_code": exc.status_code,
            "path": request.url.path,
            "method": request.method,
        },
    )
    return _error_response(
        status_code=exc.status_code,
        code=f"http_{exc.status_code}",
        message=str(exc.detail),
        request_id=_resolve_request_id(request),
    )


async def _handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    logger.warning(
        "Request validation failed",
        extra={
            "status_code": status.HTTP_422_UNPROCESSABLE_CONTENT,
            "path": request.url.path,
            "method": request.method,
            "error_count": len(exc.errors()),
        },
    )
    return _error_response(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code="validation_error",
        message="Request validation failed.",
        request_id=_resolve_request_id(request),
        details=exc.errors(),
    )


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception(
        "Unhandled server exception",
        exc_info=exc,
        extra={
            "status_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
            "path": request.url.path,
            "method": request.method,
        },
    )
    return _error_response(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        code="internal_server_error",
        message="An unexpected internal error occurred.",
        request_id=_resolve_request_id(request),
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register structured JSON exception handlers on the FastAPI application."""
    app.add_exception_handler(AppError, _handle_app_error)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _handle_validation_error)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _handle_unexpected_error)
