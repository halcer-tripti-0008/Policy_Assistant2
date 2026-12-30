import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Base application exception mapped to a consistent HTTP JSON response."""

    def __init__(self, message: str, status_code: int, code: str) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class AuthenticationError(AppError):
    def __init__(self, message: str = "Authentication required") -> None:
        super().__init__(message=message, status_code=status.HTTP_401_UNAUTHORIZED, code="authentication_error")


class AuthorizationError(AppError):
    def __init__(self, message: str = "Insufficient permissions") -> None:
        super().__init__(message=message, status_code=status.HTTP_403_FORBIDDEN, code="authorization_error")


class NotFoundError(AppError):
    def __init__(self, message: str = "Resource not found") -> None:
        super().__init__(message=message, status_code=status.HTTP_404_NOT_FOUND, code="not_found")


class ConflictError(AppError):
    def __init__(self, message: str = "Resource already exists") -> None:
        super().__init__(message=message, status_code=status.HTTP_409_CONFLICT, code="conflict")


class BadRequestError(AppError):
    def __init__(self, message: str = "Invalid request") -> None:
        super().__init__(message=message, status_code=status.HTTP_400_BAD_REQUEST, code="bad_request")


class PayloadTooLargeError(AppError):
    def __init__(self, message: str = "Uploaded file exceeds the maximum allowed size") -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            code="payload_too_large",
        )


class RateLimitError(AppError):
    def __init__(self, message: str = "Too many attempts. Please try again later.") -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="rate_limit_exceeded",
        )


def register_exception_handlers(app: FastAPI) -> None:
    """Register centralized exception handlers so error responses stay predictable."""

    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        headers = {"WWW-Authenticate": "Bearer"} if exc.status_code == status.HTTP_401_UNAUTHORIZED else None
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "code": exc.code},
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        # Strip input values so sensitive fields (e.g. passwords) are never echoed back in error logs/bodies.
        errors = [
            {
                "loc": list(err.get("loc", ())),
                "msg": err.get("msg", "Invalid value"),
                "type": err.get("type", "value_error"),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": "Validation error", "code": "validation_error", "errors": errors},
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(_request: Request, exc: IntegrityError) -> JSONResponse:
        logger.warning("Database integrity error", extra={"error_type": type(exc).__name__})
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": "Operation violates a database constraint", "code": "integrity_error"},
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_sqlalchemy_error(_request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("Database error", extra={"error_type": type(exc).__name__})
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "A database error occurred", "code": "database_error"},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled server error", extra={"error_type": type(exc).__name__})
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An internal server error occurred", "code": "internal_server_error"},
        )
