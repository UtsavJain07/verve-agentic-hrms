"""Errors as RFC 9457 problem details (`application/problem+json`).

Services raise `DomainError` subclasses (`NotFound`, `Conflict`, ...). One handler turns those,
request validation errors, routing errors and unexpected exceptions into a `Problem` body with
the request id, so clients get the same error shape everywhere. Unexpected exceptions become a
plain 500: the details go to the log, never to the client.

A few database errors are not bugs and get their own status: a concurrent edit of the same row
(412), a duplicate or a reference to a missing row (409), a change to a record that is final or a
move of an application between stages that may not follow each other, both refused by the
database's guard triggers (409), and an unreachable, overloaded or slow database (503).
"""

from collections.abc import Mapping, Sequence
from http import HTTPStatus
from typing import Any, ClassVar, Final, Self

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException

PROBLEM_MEDIA_TYPE: Final = "application/problem+json"
PROBLEM_TYPE_PREFIX: Final = "urn:verve:problem:"
INTERNAL_ERROR_DETAIL: Final = (
    "An unexpected error occurred. Quote the request id if you report it."
)
STALE_ROW_DETAIL: Final = "Someone changed this record at the same time. Read it again and retry."
DUPLICATE_DETAIL: Final = "This conflicts with an existing record, such as a duplicate email."
MISSING_REFERENCE_DETAIL: Final = "This refers to a record that does not exist or is still in use."
RECORD_FINAL_DETAIL: Final = "This record is final and can no longer change."
APPLICATION_STAGE_DETAIL: Final = "The application cannot move between these two stages."
DATABASE_SLOW_DETAIL: Final = "The database took too long to answer. Try again shortly."
DATABASE_DOWN_DETAIL: Final = "The database is unavailable. Try again shortly."
INVALID_VALUE_DETAIL: Final = (
    "A value in the request cannot be used, such as text with a NUL character or a number out "
    "of range."
)
# SQLSTATE codes (PostgreSQL appendix A).
UNIQUE_VIOLATION: Final = "23505"
FOREIGN_KEY_VIOLATION: Final = "23503"
QUERY_CANCELED: Final = "57014"
# Raised by Verve's own guard triggers when a write would change a final record.
RECORD_FINAL: Final = "VR001"
# Raised by the applications' stage guard when a move is not one the pipeline allows.
STAGE_REFUSED: Final = "VR002"

log = structlog.get_logger(__name__)


class ProblemFieldError(BaseModel):
    """One invalid field of a request.

    Attributes:
        pointer: JSON Pointer to the field, starting with its location, such as `/body/email`.
        detail: What is wrong with the field.
    """

    pointer: str
    detail: str


class Problem(BaseModel):
    """An RFC 9457 problem details body.

    Attributes:
        type: A URN naming the kind of problem, `urn:verve:problem:<slug>`.
        title: A short summary of the kind of problem.
        status: The HTTP status code.
        detail: An explanation of this occurrence.
        instance: The request path.
        request_id: The request id, also sent in the `X-Request-ID` header.
        errors: The invalid fields; only present on 422 responses.
    """

    type: str
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    request_id: str | None = None
    errors: list[ProblemFieldError] | None = None


class ProblemResponse(JSONResponse):
    """A JSON response sent as `application/problem+json`."""

    media_type = PROBLEM_MEDIA_TYPE


class DomainError(Exception):
    """Base class of errors that services raise and clients receive as problem details.

    Subclasses set the HTTP status, the slug of the problem type and its title.

    Args:
        detail: An explanation of this occurrence, safe to show to the client.
        headers: Extra response headers.
    """

    status: ClassVar[HTTPStatus] = HTTPStatus.BAD_REQUEST
    slug: ClassVar[str] = "bad-request"
    title: ClassVar[str] = "Bad request"

    def __init__(self, detail: str | None = None, *, headers: Mapping[str, str] | None = None):
        self.detail = detail or self.title
        self.headers = dict(headers or {})
        super().__init__(self.detail)


class BadRequest(DomainError):
    """The request is malformed or makes no sense (400)."""


class Unauthorized(DomainError):
    """The request needs valid credentials (401)."""

    status = HTTPStatus.UNAUTHORIZED
    slug = "unauthorized"
    title = "Unauthorized"


class Forbidden(DomainError):
    """The caller may not do this (403)."""

    status = HTTPStatus.FORBIDDEN
    slug = "forbidden"
    title = "Forbidden"


class NotFound(DomainError):
    """The resource does not exist, or the caller may not know it exists (404)."""

    status = HTTPStatus.NOT_FOUND
    slug = "not-found"
    title = "Not found"


class Conflict(DomainError):
    """The request conflicts with the current state of the resource (409)."""

    status = HTTPStatus.CONFLICT
    slug = "conflict"
    title = "Conflict"


class RecordFinal(Conflict):
    """The record is final, such as a finalized payroll run, and can no longer change (409)."""

    slug = "record-final"
    title = "Record is final"


class ApplicationStageConflict(Conflict):
    """The application cannot move to that stage from its current one (409).

    The recruiting pipeline raises it with the reason, and the database's stage guard refuses
    the same moves for any write that gets past the pipeline.
    """

    slug = "application-stage"
    title = "Stage change not allowed"


class PreconditionFailed(DomainError):
    """The `If-Match` version is stale (412)."""

    status = HTTPStatus.PRECONDITION_FAILED
    slug = "precondition-failed"
    title = "Precondition failed"


class ValidationFailed(DomainError):
    """The request is well formed but breaks a business rule (422).

    Args:
        detail: An explanation of this occurrence.
        errors: The fields at fault.
    """

    status = HTTPStatus.UNPROCESSABLE_CONTENT
    slug = "validation-failed"
    title = "Validation failed"

    def __init__(self, detail: str | None = None, *, errors: Sequence[ProblemFieldError] = ()):
        super().__init__(detail)
        self.errors = list(errors)

    @classmethod
    def for_field(cls, pointer: str, detail: str) -> Self:
        """Return the error for one field, such as `/body/exit_date`, with `detail` for both."""
        return cls(detail, errors=[ProblemFieldError(pointer=pointer, detail=detail)])


class PayloadTooLarge(DomainError):
    """The request body is larger than the route accepts (413)."""

    status = HTTPStatus.CONTENT_TOO_LARGE
    slug = "payload-too-large"
    title = "Payload too large"


class PreconditionRequired(DomainError):
    """The request must carry `If-Match` (428)."""

    status = HTTPStatus.PRECONDITION_REQUIRED
    slug = "precondition-required"
    title = "Precondition required"


class RateLimited(DomainError):
    """Too many requests; the client should retry after `retry_after` seconds (429).

    Args:
        retry_after: Seconds until the client may retry, sent as `Retry-After`.
        detail: An explanation of this occurrence.
    """

    status = HTTPStatus.TOO_MANY_REQUESTS
    slug = "rate-limited"
    title = "Too many requests"

    def __init__(self, retry_after: int, detail: str | None = None):
        super().__init__(detail, headers={"Retry-After": str(retry_after)})
        self.retry_after = retry_after


class ServiceUnavailable(DomainError):
    """A dependency the request needs is unavailable (503)."""

    status = HTTPStatus.SERVICE_UNAVAILABLE
    slug = "service-unavailable"
    title = "Service unavailable"


# How long a client waits before it asks the busy AI again.
AI_BUSY_RETRY_AFTER_SECONDS: Final = 5


class AiBusy(DomainError):
    """Every place for a model-backed request is taken; retry after a few seconds (503).

    Args:
        detail: An explanation of this occurrence.
    """

    status = HTTPStatus.SERVICE_UNAVAILABLE
    slug = "ai-busy"
    title = "AI busy"

    def __init__(self, detail: str | None = None):
        super().__init__(detail, headers={"Retry-After": str(AI_BUSY_RETRY_AFTER_SECONDS)})
        self.retry_after = AI_BUSY_RETRY_AFTER_SECONDS


def problem_response(request: Request, exc: Exception) -> ProblemResponse:
    """Turn any exception raised while handling `request` into a problem details response.

    Args:
        request: The request being handled.
        exc: The exception it raised.

    Returns:
        The response to send.
    """
    request_id: str | None = getattr(request.state, "request_id", None)
    problem, headers = _problem_for(exc)
    problem.instance = request.url.path
    problem.request_id = request_id
    if problem.status == HTTPStatus.INTERNAL_SERVER_ERROR:
        # A 500 means a bug: keep the stack for the developer, show the client nothing.
        log.error("unhandled_error", path=request.url.path, exc_info=exc)
    return ProblemResponse(
        problem.model_dump(mode="json", exclude_none=True),
        status_code=problem.status,
        headers=headers,
    )


async def handle_exception(request: Request, exc: Exception) -> ProblemResponse:
    """Exception handler registered for every error type the app turns into problem details."""
    return problem_response(request, exc)


def register_error_handlers(app: FastAPI) -> None:
    """Send domain errors, validation errors, HTTP errors and unexpected errors as problems."""
    for error_type in (DomainError, RequestValidationError, HTTPException, Exception):
        app.add_exception_handler(error_type, handle_exception)


def document_problem_responses(openapi: dict[str, Any]) -> None:
    """Describe problem details in an OpenAPI schema, in place.

    Adds the `Problem` and `ProblemFieldError` schemas, documents a `default` problem response on
    every operation, and replaces FastAPI's built-in 422 schema with `Problem`, which is what the
    API really sends. Running it twice gives the same result.

    Args:
        openapi: The schema produced by FastAPI.
    """
    schemas: dict[str, Any] = openapi.setdefault("components", {}).setdefault("schemas", {})
    problem_schema = Problem.model_json_schema(ref_template="#/components/schemas/{model}")
    schemas.update(problem_schema.pop("$defs", {}))
    schemas["Problem"] = problem_schema
    problem_content = {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": "#/components/schemas/Problem"}}}
    for path_item in openapi.get("paths", {}).values():
        for operation in path_item.values():
            responses = operation.setdefault("responses", {})
            responses["default"] = {"description": "Problem details", "content": problem_content}
            if "422" in responses:
                responses["422"] = {"description": "Validation failed", "content": problem_content}
    for unused in ("HTTPValidationError", "ValidationError"):
        schemas.pop(unused, None)


def database_problem(exc: Exception) -> DomainError | None:
    """Return the client-facing error for a database exception that is not a bug, else `None`.

    Args:
        exc: Any exception.

    Returns:
        412 for a concurrent edit, 409 for a duplicate, a missing reference, a final record or a
        refused stage change, 422 for a value the database cannot take, 503 for an unreachable
        or slow database, or `None` for anything else.
    """
    sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
    mapped: DomainError | None
    match exc:
        case StaleDataError():
            mapped = PreconditionFailed(STALE_ROW_DETAIL)
        case IntegrityError() if sqlstate == UNIQUE_VIOLATION:
            mapped = Conflict(DUPLICATE_DETAIL)
        case IntegrityError() if sqlstate == FOREIGN_KEY_VIOLATION:
            mapped = Conflict(MISSING_REFERENCE_DETAIL)
        case DBAPIError() if sqlstate == RECORD_FINAL:
            mapped = RecordFinal(RECORD_FINAL_DETAIL)
        case DBAPIError() if sqlstate == STAGE_REFUSED:
            mapped = ApplicationStageConflict(APPLICATION_STAGE_DETAIL)
        case DBAPIError() if sqlstate == QUERY_CANCELED:
            mapped = ServiceUnavailable(DATABASE_SLOW_DETAIL)
        case DataError():
            mapped = ValidationFailed(INVALID_VALUE_DETAIL)
        case OperationalError() | PoolTimeoutError():
            mapped = ServiceUnavailable(DATABASE_DOWN_DETAIL)
        case _:
            mapped = None
    return mapped


def _problem_for(exc: Exception) -> tuple[Problem, dict[str, str]]:
    mapped = database_problem(exc)
    if mapped is not None:
        log.warning("database_error_mapped", error=type(exc).__name__, status=mapped.status)
        exc = mapped
    match exc:
        case DomainError():
            errors = exc.errors if isinstance(exc, ValidationFailed) else None
            return _problem(exc.status, exc.slug, exc.title, exc.detail, errors), exc.headers
        case RequestValidationError():
            fields = [_field_error(error) for error in exc.errors()]
            return _problem_for(ValidationFailed("The request has invalid fields.", errors=fields))
        case HTTPException():
            status = HTTPStatus(exc.status_code)
            # Starlette's default detail only repeats the status phrase, so it is left out.
            detail = exc.detail if exc.detail != status.phrase else None
            slug = status.phrase.lower().replace(" ", "-")
            problem = _problem(status, slug, status.phrase.capitalize(), detail)
            return problem, dict(exc.headers or {})
        case _:
            status = HTTPStatus.INTERNAL_SERVER_ERROR
            return _problem(status, "internal-error", "Internal error", INTERNAL_ERROR_DETAIL), {}


def _problem(
    status: HTTPStatus,
    slug: str,
    title: str,
    detail: str | None,
    errors: list[ProblemFieldError] | None = None,
) -> Problem:
    return Problem(
        type=PROBLEM_TYPE_PREFIX + slug,
        title=title,
        status=status,
        detail=detail,
        errors=errors,
    )


def _field_error(error: Mapping[str, Any]) -> ProblemFieldError:
    # JSON Pointer (RFC 6901) escapes "~" and "/" inside each part of the location.
    parts = (str(part).replace("~", "~0").replace("/", "~1") for part in error["loc"])
    return ProblemFieldError(pointer="/" + "/".join(parts), detail=str(error["msg"]))
