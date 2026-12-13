"""Every error reaches the client as RFC 9457 problem details."""

import copy
import secrets
from collections.abc import Callable
from http import HTTPStatus
from typing import Annotated

import httpx
import psycopg
import pytest
from fastapi import FastAPI, Query
from psycopg import errors as pg
from pydantic import BaseModel
from sqlalchemy.exc import (
    DatabaseError,
    DataError,
    IntegrityError,
    OperationalError,
    ProgrammingError,
)
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm.exc import StaleDataError
from starlette.exceptions import HTTPException

from testkit import LogCapture
from verve.core.errors import (
    APPLICATION_STAGE_DETAIL,
    DATABASE_DOWN_DETAIL,
    DATABASE_SLOW_DETAIL,
    DUPLICATE_DETAIL,
    INTERNAL_ERROR_DETAIL,
    INVALID_VALUE_DETAIL,
    MISSING_REFERENCE_DETAIL,
    PROBLEM_MEDIA_TYPE,
    RECORD_FINAL_DETAIL,
    STALE_ROW_DETAIL,
    ApplicationStageConflict,
    BadRequest,
    Conflict,
    DomainError,
    Forbidden,
    NotFound,
    PreconditionFailed,
    PreconditionRequired,
    ProblemFieldError,
    RateLimited,
    RecordFinal,
    ServiceUnavailable,
    Unauthorized,
    ValidationFailed,
    database_problem,
    document_problem_responses,
)

DOMAIN_ERRORS: dict[str, type[DomainError]] = {
    error.slug: error
    for error in (
        BadRequest,
        Unauthorized,
        Forbidden,
        NotFound,
        Conflict,
        PreconditionFailed,
        PreconditionRequired,
        ServiceUnavailable,
    )
}
REQUEST_ID = "req-0123456789"
STATEMENT = "INSERT INTO app.users (email) VALUES (%(email)s)"


def raised_by_a_trigger(sqlstate: str) -> psycopg.DatabaseError:
    """What psycopg raises for a code of Verve's own, which it has no class for."""
    error = psycopg.DatabaseError("refused by a guard trigger")
    error.sqlstate = sqlstate
    return error


# What SQLAlchemy raises for each database failure, built without a database.
DATABASE_ERRORS: dict[str, Callable[[], Exception]] = {
    "stale": lambda: StaleDataError("UPDATE expected to update 1 row(s); 0 were matched."),
    "duplicate": lambda: IntegrityError(STATEMENT, {}, pg.UniqueViolation("duplicate key")),
    "missing": lambda: IntegrityError(STATEMENT, {}, pg.ForeignKeyViolation("not present")),
    "slow": lambda: OperationalError(STATEMENT, {}, pg.QueryCanceled("statement timeout")),
    "nul": lambda: DataError(STATEMENT, {}, psycopg.DataError("text cannot contain NUL")),
    "range": lambda: DataError(STATEMENT, {}, pg.NumericValueOutOfRange("out of range")),
    "down": lambda: OperationalError(STATEMENT, {}, psycopg.OperationalError("refused")),
    "pool": lambda: PoolTimeoutError("QueuePool limit of size 5 overflow 5 reached"),
    "check": lambda: IntegrityError(STATEMENT, {}, pg.CheckViolation("violates check")),
    "not_null": lambda: IntegrityError(STATEMENT, {}, pg.NotNullViolation("null value")),
    "no_table": lambda: ProgrammingError(STATEMENT, {}, pg.UndefinedTable("no such table")),
    "no_state": lambda: IntegrityError(STATEMENT, {}, Exception("a driver without codes")),
    "final": lambda: DatabaseError(STATEMENT, {}, raised_by_a_trigger("VR001")),
    "stage": lambda: DatabaseError(STATEMENT, {}, raised_by_a_trigger("VR002")),
    "other_code": lambda: DatabaseError(STATEMENT, {}, raised_by_a_trigger("VR999")),
    "bug": lambda: RuntimeError("not a database error"),
}
MAPPED_DATABASE_ERRORS = {
    "stale": (PreconditionFailed, STALE_ROW_DETAIL),
    "duplicate": (Conflict, DUPLICATE_DETAIL),
    "missing": (Conflict, MISSING_REFERENCE_DETAIL),
    "slow": (ServiceUnavailable, DATABASE_SLOW_DETAIL),
    "nul": (ValidationFailed, INVALID_VALUE_DETAIL),
    "range": (ValidationFailed, INVALID_VALUE_DETAIL),
    "down": (ServiceUnavailable, DATABASE_DOWN_DETAIL),
    "pool": (ServiceUnavailable, DATABASE_DOWN_DETAIL),
    "final": (RecordFinal, RECORD_FINAL_DETAIL),
    "stage": (ApplicationStageConflict, APPLICATION_STAGE_DETAIL),
}


class NewEmployee(BaseModel):
    name: str


@pytest.fixture
def crash_password() -> str:
    return secrets.token_hex(8)


@pytest.fixture
def app(app: FastAPI, crash_password: str) -> FastAPI:
    @app.get("/errors/domain/{slug}")
    async def raise_domain_error(slug: str) -> None:
        raise DOMAIN_ERRORS[slug]

    @app.get("/errors/not-found")
    async def raise_not_found() -> None:
        raise NotFound("Employee 7 does not exist.")

    @app.get("/errors/rate-limited")
    async def raise_rate_limited() -> None:
        raise RateLimited(retry_after=30)

    @app.post("/errors/business-rule")
    async def raise_validation_failed() -> None:
        field = ProblemFieldError(pointer="/body/start", detail="overlaps another leave")
        raise ValidationFailed("The leave overlaps another one.", errors=[field])

    @app.get("/errors/query")
    async def typed_query(
        limit: int, tag: Annotated[str, Query(alias="a/b~c")]
    ) -> dict[str, object]:
        return {"limit": limit, "tag": tag}

    @app.post("/errors/body")
    async def typed_body(employee: NewEmployee) -> NewEmployee:
        return employee

    @app.get("/errors/http")
    async def raise_http_exception() -> None:
        raise HTTPException(HTTPStatus.CONFLICT, detail="The version is stale.")

    @app.get("/errors/crash")
    async def crash() -> None:
        raise RuntimeError(f"cannot reach postgresql://verve:{crash_password}@db/verve")

    @app.get("/errors/database/{kind}")
    async def raise_database_error(kind: str) -> None:
        raise DATABASE_ERRORS[kind]()

    return app


def assert_problem(response: httpx.Response, status: HTTPStatus) -> dict[str, object]:
    assert response.status_code == status
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    body: dict[str, object] = response.json()
    assert body["status"] == status
    assert body["instance"] == response.request.url.path
    assert body["request_id"] == response.headers["x-request-id"]
    return body


@pytest.mark.parametrize("slug", sorted(DOMAIN_ERRORS))
async def test_domain_errors_carry_their_status_type_and_title(
    client: httpx.AsyncClient, slug: str
) -> None:
    error = DOMAIN_ERRORS[slug]

    response = await client.get(f"/errors/domain/{slug}", headers={"X-Request-ID": REQUEST_ID})

    body = assert_problem(response, error.status)
    assert body == {
        "type": f"urn:verve:problem:{slug}",
        "title": error.title,
        "status": error.status,
        "detail": error.title,
        "instance": f"/errors/domain/{slug}",
        "request_id": REQUEST_ID,
    }


async def test_domain_errors_carry_their_detail(client: httpx.AsyncClient) -> None:
    response = await client.get("/errors/not-found")

    assert assert_problem(response, HTTPStatus.NOT_FOUND)["detail"] == "Employee 7 does not exist."


async def test_rate_limits_tell_the_client_when_to_retry(client: httpx.AsyncClient) -> None:
    response = await client.get("/errors/rate-limited")

    body = assert_problem(response, HTTPStatus.TOO_MANY_REQUESTS)
    assert body["type"] == "urn:verve:problem:rate-limited"
    assert response.headers["retry-after"] == "30"


async def test_business_rule_failures_list_the_fields(client: httpx.AsyncClient) -> None:
    response = await client.post("/errors/business-rule")

    body = assert_problem(response, HTTPStatus.UNPROCESSABLE_CONTENT)
    assert body["type"] == "urn:verve:problem:validation-failed"
    assert body["errors"] == [{"pointer": "/body/start", "detail": "overlaps another leave"}]


async def test_invalid_query_parameters_become_field_errors(client: httpx.AsyncClient) -> None:
    response = await client.get("/errors/query", params={"limit": "many"})

    body = assert_problem(response, HTTPStatus.UNPROCESSABLE_CONTENT)
    assert body["type"] == "urn:verve:problem:validation-failed"
    assert body["detail"] == "The request has invalid fields."
    errors = body["errors"]
    assert isinstance(errors, list)
    assert [error["pointer"] for error in errors] == ["/query/limit", "/query/a~1b~0c"]


async def test_invalid_bodies_become_field_errors(client: httpx.AsyncClient) -> None:
    response = await client.post("/errors/body", json={})

    body = assert_problem(response, HTTPStatus.UNPROCESSABLE_CONTENT)
    assert body["errors"] == [{"pointer": "/body/name", "detail": "Field required"}]


async def test_unknown_paths_are_not_found_problems(client: httpx.AsyncClient) -> None:
    response = await client.get("/nowhere", headers={"X-Request-ID": REQUEST_ID})

    assert assert_problem(response, HTTPStatus.NOT_FOUND) == {
        "type": "urn:verve:problem:not-found",
        "title": "Not found",
        "status": 404,
        "instance": "/nowhere",
        "request_id": REQUEST_ID,
    }


async def test_wrong_methods_keep_the_allow_header(client: httpx.AsyncClient) -> None:
    response = await client.delete("/api/v1/meta")

    body = assert_problem(response, HTTPStatus.METHOD_NOT_ALLOWED)
    assert body["type"] == "urn:verve:problem:method-not-allowed"
    assert body["title"] == "Method not allowed"
    assert "detail" not in body
    assert response.headers["allow"] == "GET"


async def test_http_exceptions_keep_their_own_detail(client: httpx.AsyncClient) -> None:
    response = await client.get("/errors/http")

    body = assert_problem(response, HTTPStatus.CONFLICT)
    assert body["type"] == "urn:verve:problem:conflict"
    assert body["detail"] == "The version is stale."


async def test_unexpected_errors_hide_details_from_the_client(
    client: httpx.AsyncClient, crash_password: str
) -> None:
    response = await client.get("/errors/crash", headers={"X-Request-ID": REQUEST_ID})

    body = assert_problem(response, HTTPStatus.INTERNAL_SERVER_ERROR)
    assert body["type"] == "urn:verve:problem:internal-error"
    assert body["detail"] == INTERNAL_ERROR_DETAIL
    assert "RuntimeError" not in response.text
    assert crash_password not in response.text


async def test_unexpected_errors_are_logged_with_a_redacted_traceback(
    client: httpx.AsyncClient, logs: LogCapture, crash_password: str
) -> None:
    await client.get("/errors/crash", headers={"X-Request-ID": REQUEST_ID})

    (record,) = logs.events("unhandled_error")
    assert record["level"] == "error"
    assert record["request_id"] == REQUEST_ID
    assert record["path"] == "/errors/crash"
    assert (
        "RuntimeError: cannot reach postgresql://verve:[redacted]@db/verve" in record["exception"]
    )
    assert crash_password not in logs.text


def test_openapi_documents_problem_details(app: FastAPI) -> None:
    schema = app.openapi()

    schemas = schema["components"]["schemas"]
    assert {"Problem", "ProblemFieldError"} <= set(schemas)
    assert not {"HTTPValidationError", "ValidationError"} & set(schemas)
    problem_ref = {"$ref": "#/components/schemas/Problem"}
    for path_item in schema["paths"].values():
        for operation in path_item.values():
            default = operation["responses"]["default"]
            assert default["content"][PROBLEM_MEDIA_TYPE]["schema"] == problem_ref
    query_responses = schema["paths"]["/errors/query"]["get"]["responses"]
    assert query_responses["422"]["content"] == {PROBLEM_MEDIA_TYPE: {"schema": problem_ref}}


def test_documenting_problems_twice_changes_nothing(app: FastAPI) -> None:
    schema = app.openapi()
    once = copy.deepcopy(schema)

    document_problem_responses(schema)

    assert schema == once


@pytest.mark.parametrize("kind", sorted(MAPPED_DATABASE_ERRORS))
def test_database_errors_that_are_not_bugs_are_mapped(kind: str) -> None:
    error_class, detail = MAPPED_DATABASE_ERRORS[kind]

    mapped = database_problem(DATABASE_ERRORS[kind]())

    assert type(mapped) is error_class
    assert mapped.detail == detail


@pytest.mark.parametrize("kind", sorted(set(DATABASE_ERRORS) - set(MAPPED_DATABASE_ERRORS)))
def test_other_errors_are_left_to_the_bug_handler(kind: str) -> None:
    assert database_problem(DATABASE_ERRORS[kind]()) is None


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        ("stale", HTTPStatus.PRECONDITION_FAILED),
        ("duplicate", HTTPStatus.CONFLICT),
        ("missing", HTTPStatus.CONFLICT),
        ("slow", HTTPStatus.SERVICE_UNAVAILABLE),
        ("nul", HTTPStatus.UNPROCESSABLE_CONTENT),
        ("down", HTTPStatus.SERVICE_UNAVAILABLE),
        ("pool", HTTPStatus.SERVICE_UNAVAILABLE),
        ("final", HTTPStatus.CONFLICT),
        ("stage", HTTPStatus.CONFLICT),
    ],
)
async def test_clients_get_a_problem_for_a_mapped_database_error(
    client: httpx.AsyncClient, logs: LogCapture, kind: str, status: HTTPStatus
) -> None:
    response = await client.get(f"/errors/database/{kind}")

    body = assert_problem(response, status)
    assert body["detail"] == MAPPED_DATABASE_ERRORS[kind][1]
    assert "INSERT" not in response.text
    (record,) = logs.events("database_error_mapped")
    assert record["level"] == "warning"
    assert record["status"] == status
    assert not logs.events("unhandled_error")


async def test_a_change_to_a_final_record_is_a_record_final_conflict(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/errors/database/final")

    body = assert_problem(response, HTTPStatus.CONFLICT)
    assert body["type"] == "urn:verve:problem:record-final"
    assert body["title"] == "Record is final"


async def test_a_refused_stage_change_is_an_application_stage_conflict(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/errors/database/stage")

    body = assert_problem(response, HTTPStatus.CONFLICT)
    assert body["type"] == "urn:verve:problem:application-stage"
    assert body["title"] == "Stage change not allowed"


async def test_an_unmapped_database_error_is_a_bug(
    client: httpx.AsyncClient, logs: LogCapture
) -> None:
    response = await client.get("/errors/database/check")

    body = assert_problem(response, HTTPStatus.INTERNAL_SERVER_ERROR)
    assert body["detail"] == INTERNAL_ERROR_DETAIL
    assert "violates check" not in response.text
    assert logs.events("unhandled_error")
    assert not logs.events("database_error_mapped")


def test_a_business_rule_on_one_field_names_the_field() -> None:
    error = ValidationFailed.for_field("/body/exit_date", "The exit date is before the join date.")

    assert error.detail == "The exit date is before the join date."
    assert error.errors == [
        ProblemFieldError(
            pointer="/body/exit_date", detail="The exit date is before the join date."
        )
    ]
    assert error.status == HTTPStatus.UNPROCESSABLE_CONTENT
