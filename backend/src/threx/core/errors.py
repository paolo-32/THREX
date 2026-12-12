"""Domain errors and their HTTP form.

Responses are deliberately generic: they never say which check failed or which
actor name was configured (ADR-017). Details go to the server log instead.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


class DomainError(Exception):
    """Base class for errors that map to a fixed HTTP response."""

    status_code = 500
    code = "error"
    message = "Unexpected error."


class Unauthenticated(DomainError):
    status_code = 401
    code = "unauthenticated"
    message = "Authentication required."


class Forbidden(DomainError):
    status_code = 403
    code = "forbidden"
    message = "You are not allowed to do this."


class NotFound(DomainError):
    status_code = 404
    code = "not_found"
    message = "Not found."


class InvalidInput(DomainError):
    status_code = 422
    code = "invalid_input"
    message = "The input is not valid."


class Conflict(DomainError):
    status_code = 409
    code = "conflict"
    message = "This conflicts with existing data."


def _handle_domain_error(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message}},
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _handle_domain_error)
