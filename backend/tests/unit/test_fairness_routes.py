"""The fairness audit routes: their paths, names, response models and access checks.

Only HR and admins (`recruiting.manage`) start and read audits, and starting one is rate
limited, since it calls a model many times. Without a database, a route that lets the caller in
answers 503.
"""

import uuid
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from testkit import bearer
from verve.core.permissions import Permission, has_permission
from verve.core.security import Principal, Role
from verve.modules.recruiting.fairness_schemas import FairnessAuditRequest

PREFIX: Final = "/api/v1/recruiting"
# (method, path) -> (route name, success status, success body)
ROUTES: Final = {
    ("POST", "/requisitions/{requisition_id}/fairness-audits"): (
        "start_fairness_audit",
        "202",
        "FairnessAudit",
    ),
    ("GET", "/requisitions/{requisition_id}/fairness-audits"): (
        "list_fairness_audits",
        "200",
        "FairnessAuditSummary[]",
    ),
    ("GET", "/fairness-audits/{audit_id}"): ("get_fairness_audit", "200", "FairnessAudit"),
}
HEADERS: Final = {"Idempotency-Key": "fairness-test"}
LET_IN: Final = (503, "urn:verve:problem:service-unavailable")
AUDITS_AN_HOUR: Final = 4


def person(role: Role) -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)


def body_name(schema: dict[str, Any]) -> str | None:
    if "$ref" in schema:
        return str(schema["$ref"]).rsplit("/", 1)[-1]
    if schema.get("type") == "array":
        return f"{body_name(schema['items'])}[]"
    return None


def success(operation: dict[str, Any]) -> tuple[str, str | None]:
    ((status, response),) = [
        (code, body) for code, body in operation["responses"].items() if code.startswith("2")
    ]
    return status, body_name(
        response.get("content", {}).get("application/json", {}).get("schema", {})
    )


async def call(
    client: httpx.AsyncClient, method: str, path: str, headers: dict[str, str]
) -> httpx.Response:
    url = PREFIX + path.format(requisition_id=uuid.uuid4(), audit_id=uuid.uuid4())
    body: dict[str, Any] | None = {} if method == "POST" else None
    return await client.request(method, url, headers=HEADERS | headers, json=body)


def test_every_route_has_its_final_path_name_and_response_model(app: FastAPI) -> None:
    schema = app.openapi()
    names = {name for name, *_ in ROUTES.values()}
    found = {
        (method.upper(), path.removeprefix(PREFIX)): (operation["operationId"], *success(operation))
        for path, item in schema["paths"].items()
        for method, operation in item.items()
        if operation["operationId"] in names
    }

    assert found == ROUTES


async def test_every_route_needs_a_signed_in_person(client: httpx.AsyncClient) -> None:
    for method, path in ROUTES:
        assert (await call(client, method, path, {})).status_code == 401, (method, path)


@pytest.mark.parametrize("role", list(Role))
async def test_only_hr_and_admins_are_let_in(
    app: FastAPI, client: httpx.AsyncClient, role: Role
) -> None:
    caller = person(role)
    allowed = has_permission(caller, Permission.RECRUITING_MANAGE)

    for method, path in ROUTES:
        response = await call(client, method, path, bearer(app, caller))
        if allowed:
            assert (response.status_code, response.json()["type"]) == LET_IN, (method, path)
        else:
            assert response.status_code == 403, (method, path)
    assert allowed is (role in {Role.HR, Role.ADMIN})


async def test_starting_audits_is_rate_limited_per_person(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    method, path = "POST", "/requisitions/{requisition_id}/fairness-audits"
    hr = bearer(app, person(Role.HR))

    statuses = [
        (await call(client, method, path, hr)).status_code for _ in range(AUDITS_AN_HOUR + 1)
    ]

    assert 429 not in statuses[:AUDITS_AN_HOUR]
    assert statuses[AUDITS_AN_HOUR] == 429


def test_an_audit_samples_three_to_ten_resumes_or_the_default() -> None:
    assert FairnessAuditRequest.model_validate({}).sample_size is None
    for size in (3, 10):
        assert FairnessAuditRequest.model_validate({"sample_size": size}).sample_size == size
    for wrong in ({"sample_size": 2}, {"sample_size": 11}, {"seed": 1}):
        with pytest.raises(ValidationError):
            FairnessAuditRequest.model_validate(wrong)
