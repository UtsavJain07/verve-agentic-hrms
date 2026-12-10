"""Every error reaches the client as RFC 9457 problem details."""

import copy
import secrets
from http import HTTPStatus
from typing import Annotated

import httpx
import pytest
from fastapi import FastAPI, Query
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from testkit import LogCapture
from verve.core.errors import (
    INTERNAL_ERROR_DETAIL,
    PROBLEM_MEDIA_TYPE,
    BadRequest,
    Conflict,
    DomainError,
    Forbidden,
    NotFound,
    PreconditionFailed,
    PreconditionRequired,
    ProblemFieldError,
    RateLimited,
    ServiceUnavailable,
    Unauthorized,
    ValidationFailed,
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
