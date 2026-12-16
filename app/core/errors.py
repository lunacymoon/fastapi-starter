"""Domain errors and a single, consistent error response format.

Every error response has the shape::

    {
      "error": {
        "code": "BOOKMARK_NOT_FOUND",
        "message": "Bookmark 42 not found",
        "details": null,
        "request_id": "3f0c..."
      }
    }
"""

import logging
from collections.abc import Mapping
from enum import Enum
from types import MappingProxyType
from typing import Any, ClassVar, Optional, Union

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class ErrorCode(str, Enum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    HTTP_ERROR = "HTTP_ERROR"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    BOOKMARK_NOT_FOUND = "BOOKMARK_NOT_FOUND"
    BOOKMARK_ALREADY_EXISTS = "BOOKMARK_ALREADY_EXISTS"
    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    INVALID_REFRESH_TOKEN = "INVALID_REFRESH_TOKEN"
    REFRESH_TOKEN_REUSED = "REFRESH_TOKEN_REUSED"
    EMAIL_ALREADY_REGISTERED = "EMAIL_ALREADY_REGISTERED"
    TOO_MANY_LOGIN_ATTEMPTS = "TOO_MANY_LOGIN_ATTEMPTS"


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str
    details: Optional[Any] = None
    request_id: Optional[str] = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class AppError(Exception):
    """Base class for expected, client-facing errors raised by the service layer."""

    status_code: int = status.HTTP_400_BAD_REQUEST
    code: ErrorCode = ErrorCode.HTTP_ERROR
    default_headers: ClassVar[Mapping[str, str]] = MappingProxyType({})

    def __init__(
        self,
        message: str,
        *,
        details: Optional[Any] = None,
        headers: Optional[dict[str, str]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details
        self.headers: dict[str, str] = {**self.default_headers, **(headers or {})}


class NotFoundError(AppError):
    status_code = status.HTTP_404_NOT_FOUND
    code = ErrorCode.NOT_FOUND


class ConflictError(AppError):
    status_code = status.HTTP_409_CONFLICT


class BookmarkNotFoundError(NotFoundError):
    code = ErrorCode.BOOKMARK_NOT_FOUND


class BookmarkAlreadyExistsError(ConflictError):
    code = ErrorCode.BOOKMARK_ALREADY_EXISTS


class AuthenticationError(AppError):
    """401. Always carries `WWW-Authenticate: Bearer` (RFC 6750)."""

    status_code = status.HTTP_401_UNAUTHORIZED
    code = ErrorCode.NOT_AUTHENTICATED
    default_headers = MappingProxyType({"WWW-Authenticate": "Bearer"})


class InvalidCredentialsError(AuthenticationError):
    code = ErrorCode.INVALID_CREDENTIALS


class InvalidRefreshTokenError(AuthenticationError):
    code = ErrorCode.INVALID_REFRESH_TOKEN


class RefreshTokenReusedError(AuthenticationError):
    code = ErrorCode.REFRESH_TOKEN_REUSED


class EmailAlreadyRegisteredError(ConflictError):
    code = ErrorCode.EMAIL_ALREADY_REGISTERED


class TooManyLoginAttemptsError(AppError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    code = ErrorCode.TOO_MANY_LOGIN_ATTEMPTS


# --------------------------------------------------------------------------- helpers


def error_responses(*status_codes: int) -> dict[Union[int, str], dict[str, Any]]:
    """OpenAPI helper: document the shared error schema on a route."""
    return {code: {"model": ErrorResponse} for code in status_codes}


def _error_response(
    request: Request,
    status_code: int,
    code: ErrorCode,
    message: str,
    details: Optional[Any] = None,
    extra_headers: Optional[dict[str, str]] = None,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, details=details, request_id=request_id)
    )
    headers = dict(extra_headers or {})
    if request_id:
        headers["X-Request-ID"] = request_id
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder(body),
        headers=headers or None,
    )


# --------------------------------------------------------------------------- handlers

_HTTP_STATUS_TO_CODE = {
    status.HTTP_404_NOT_FOUND: ErrorCode.NOT_FOUND,
    status.HTTP_405_METHOD_NOT_ALLOWED: ErrorCode.METHOD_NOT_ALLOWED,
}


async def app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return _error_response(
        request, exc.status_code, exc.code, exc.message, exc.details, exc.headers
    )


async def validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    details = [
        {"loc": list(err["loc"]), "msg": err["msg"], "type": err["type"]} for err in exc.errors()
    ]
    return _error_response(
        request,
        422,  # literal: the constant was renamed across Starlette versions
        ErrorCode.VALIDATION_ERROR,
        "Request validation failed",
        details,
    )


async def http_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _HTTP_STATUS_TO_CODE.get(exc.status_code, ErrorCode.HTTP_ERROR)
    headers: Optional[dict[str, str]] = getattr(exc, "headers", None)
    return _error_response(request, exc.status_code, code, str(exc.detail), extra_headers=headers)


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled exception", exc_info=exc)
    return _error_response(
        request,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        ErrorCode.INTERNAL_ERROR,
        "Internal server error",
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_error_handler)
    app.add_exception_handler(Exception, unhandled_error_handler)
