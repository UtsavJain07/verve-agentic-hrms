"""The rubric and screening routes: their paths, names, response models and access checks.

Every route has its final shape: hiring managers, HR and admins read (`recruiting.read`), HR and
admins write (`recruiting.manage`), and the two routes that call a model are rate limited. What
the routes do with rubrics and screenings is tested against the database in the integration
tests; without a database, a route that lets the caller in answers 503.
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
from verve.modules.recruiting.screening_schemas import (
    RubricCreate,
    RubricCriterionIn,
    RubricUpdate,
    ScreeningRequest,
    ScreeningSettings,
)

PREFIX: Final = "/api/v1/recruiting"
READ, MANAGE = Permission.RECRUITING_READ, Permission.RECRUITING_MANAGE
# (method, path) -> (route name, permission, success status, success body's component)
ROUTES: Final = {
    ("GET", "/requisitions/{requisition_id}/rubric"): ("get_rubric", READ, "200", "RubricView"),
    ("POST", "/requisitions/{requisition_id}/rubric/draft"): (
        "draft_rubric",
        MANAGE,
        "201",
        "Rubric",
    ),
    ("POST", "/requisitions/{requisition_id}/rubric"): ("create_rubric", MANAGE, "201", "Rubric"),
    ("PUT", "/rubrics/{rubric_id}"): ("update_rubric", MANAGE, "200", "Rubric"),
    ("POST", "/rubrics/{rubric_id}/submit"): ("submit_rubric", MANAGE, "200", "Rubric"),
    ("PUT", "/requisitions/{requisition_id}/screening-settings"): (
        "update_screening_settings",
        MANAGE,
        "200",
        "ScreeningSettings",
    ),
    ("POST", "/requisitions/{requisition_id}/screenings"): (
        "start_screening",
        MANAGE,
        "202",
        "ScreeningBatch",
    ),
    ("GET", "/requisitions/{requisition_id}/screenings"): (
        "list_screenings",
        READ,
        "200",
        "ScreeningList",
    ),
    ("GET", "/screening-batches/{batch_id}"): (
        "get_screening_batch",
        READ,
        "200",
        "ScreeningBatch",
    ),
    ("GET", "/screenings/{screening_id}"): ("get_screening", READ, "200", "Screening"),
    ("GET", "/applications/{application_id}/screening"): (
        "get_application_screening",
        READ,
        "200",
        "Screening",
    ),
}
CRITERIA: Final = [
    {"name": name, "description": f"Evidence of {name.lower()} in recent work.", "weight": 25}
    for name in ("Python", "Postgres", "Testing", "Communication")
]
# A body each route accepts, so a request that is let in reaches the route itself.
BODIES: Final[dict[str, Any]] = {
    "create_rubric": {"criteria": CRITERIA},
    "update_rubric": {"criteria": CRITERIA},
    "update_screening_settings": {"blind_screening": True},
    "start_screening": {},
}
HEADERS: Final = {"If-Match": '"1"', "Idempotency-Key": "screening-test"}
# A route that is let in needs the database, which unit tests have none of.
LET_IN: Final = {(503, "urn:verve:problem:service-unavailable")}
# The routes that call a model, and how many calls an hour each person gets.
RATE_LIMITED: Final = {"draft_rubric": 10, "start_screening": 6}


def person(role: Role) -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)


def success(operation: dict[str, Any]) -> tuple[str, str | None]:
    """The operation's success status and the component its body refers to."""
    ((status, response),) = [
        (code, body) for code, body in operation["responses"].items() if code.startswith("2")
    ]
    schema = response.get("content", {}).get("application/json", {}).get("schema", {})
    ref = schema.get("$ref")
    return status, None if ref is None else ref.rsplit("/", 1)[-1]


def url_of(path: str) -> str:
    ids = {name: uuid.uuid4() for name in ("requisition_id", "rubric_id", "batch_id")}
    ids |= {"screening_id": uuid.uuid4(), "application_id": uuid.uuid4()}
    return PREFIX + path.format(**ids)


async def call(
    client: httpx.AsyncClient, method: str, path: str, headers: dict[str, str]
) -> httpx.Response:
    name = ROUTES[method, path][0]
    return await client.request(
        method, url_of(path), headers=HEADERS | headers, json=BODIES.get(name)
    )


def test_every_route_has_its_final_path_name_and_response_model(app: FastAPI) -> None:
    schema = app.openapi()
    found = {
        (method.upper(), path.removeprefix(PREFIX)): (operation["operationId"], *success(operation))
        for path, item in schema["paths"].items()
        for method, operation in item.items()
        if operation["operationId"] in {name for name, *_ in ROUTES.values()}
    }

    assert found == {key: (name, *rest) for key, (name, _, *rest) in ROUTES.items()}
    assert all(
        schema["paths"][PREFIX + path][method.lower()]["tags"] == ["recruiting"]
        for method, path in ROUTES
    )


def test_edits_need_if_match_and_a_batch_takes_an_idempotency_key(app: FastAPI) -> None:
    paths = app.openapi()["paths"]

    def headers(method: str, path: str) -> set[str]:
        parameters = paths[PREFIX + path][method.lower()].get("parameters", [])
        return {parameter["name"] for parameter in parameters if parameter["in"] == "header"}

    assert headers("PUT", "/rubrics/{rubric_id}") == {"If-Match"}
    assert headers("POST", "/rubrics/{rubric_id}/submit") == {"If-Match"}
    assert headers("POST", "/requisitions/{requisition_id}/screenings") == {"Idempotency-Key"}


async def test_every_route_needs_a_signed_in_person(client: httpx.AsyncClient) -> None:
    for method, path in ROUTES:
        response = await call(client, method, path, {})
        assert response.status_code == 401, (method, path)


@pytest.mark.parametrize("role", list(Role))
async def test_each_role_is_let_in_exactly_where_its_permissions_allow(
    app: FastAPI, client: httpx.AsyncClient, role: Role
) -> None:
    caller = person(role)
    wrong: list[tuple[str, int]] = []

    for (method, path), (name, permission, *_) in ROUTES.items():
        response = await call(client, method, path, bearer(app, caller))
        if has_permission(caller, permission):
            outcome = (response.status_code, response.json()["type"])
            if outcome not in LET_IN:
                wrong.append((name, response.status_code))
        elif response.status_code != 403:
            wrong.append((name, response.status_code))
    assert wrong == []


@pytest.mark.parametrize(("name", "limit"), sorted(RATE_LIMITED.items()))
async def test_the_routes_that_call_a_model_are_rate_limited_per_person(
    app: FastAPI, client: httpx.AsyncClient, name: str, limit: int
) -> None:
    ((method, path),) = [key for key, (route, *_) in ROUTES.items() if route == name]
    hr, other = bearer(app, person(Role.HR)), bearer(app, person(Role.ADMIN))

    statuses = [(await call(client, method, path, hr)).status_code for _ in range(limit + 1)]

    assert 429 not in statuses[:limit]
    assert statuses[limit] == 429
    assert (await call(client, method, path, other)).status_code != 429


async def test_a_body_is_checked_only_after_access(app: FastAPI, client: httpx.AsyncClient) -> None:
    url = url_of("/requisitions/{requisition_id}/rubric")

    response = await client.post(url, headers=bearer(app, person(Role.MANAGER)), json={})

    assert response.status_code == 403


@pytest.mark.parametrize("body", [RubricCreate, RubricUpdate], ids=["create", "update"])
def test_a_rubric_has_four_to_eight_criteria(body: type[RubricCreate | RubricUpdate]) -> None:
    criteria = body.model_json_schema()["properties"]["criteria"]

    assert (criteria["minItems"], criteria["maxItems"]) == (4, 8)
    # The service counts them, so a wrong count answers 422 `rubric-invalid`, not a body error.
    for count in (3, 9):
        assert len(body.model_validate({"criteria": CRITERIA[:1] * count}).criteria) == count


@pytest.mark.parametrize(
    "change",
    [
        {"id": "c9"},
        {"id": "c0"},
        {"name": "x"},
        {"name": "x" * 61},
        {"description": "Too short"},
        {"description": "x" * 301},
        {"weight": 0},
        {"weight": 101},
        {"surprise": True},
    ],
)
def test_a_criterion_refuses_what_breaks_its_shape(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        RubricCriterionIn.model_validate(CRITERIA[0] | change)


def test_a_criterion_keeps_its_id_and_is_not_a_must_have_unless_said() -> None:
    criterion = RubricCriterionIn.model_validate(CRITERIA[0] | {"id": "c8"})

    assert (criterion.id, criterion.must_have) == ("c8", False)


def test_a_batch_screens_every_eligible_application_or_one_to_sixty_named() -> None:
    assert ScreeningRequest.model_validate({}).application_ids is None
    named = [uuid.uuid4() for _ in range(60)]
    assert ScreeningRequest.model_validate({"application_ids": named}).application_ids == named
    for wrong in ([], [uuid.uuid4() for _ in range(61)]):
        with pytest.raises(ValidationError):
            ScreeningRequest.model_validate({"application_ids": wrong})


def test_screening_settings_take_the_blind_switch_only() -> None:
    assert ScreeningSettings.model_validate({"blind_screening": True}).blind_screening is True
    with pytest.raises(ValidationError):
        ScreeningSettings.model_validate({"blind_screening": True, "anonymous": True})
