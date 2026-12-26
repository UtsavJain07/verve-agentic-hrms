"""The Ask your data routes: their paths, names, response models and access checks.

Managers, HR and admins (`analytics.query`) use every route; employees none. Asking calls a
model, so it is rate limited. Without a database, a route that lets the caller in answers 503,
except the catalogue, which is built from code and answers 200.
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
from verve.modules.analytics.schemas import AnalyticsPinCreate, AnalyticsQuestion

PREFIX: Final = "/api/v1/analytics"
# (method, path) -> (route name, success statuses with their bodies)
ROUTES: Final = {
    ("GET", "/catalogue"): ("get_analytics_catalogue", {"200": "AnalyticsCatalogue"}),
    ("GET", "/dashboards"): ("get_analytics_dashboards", {"200": "AnalyticsDashboards"}),
    ("POST", "/questions"): ("ask_analytics_question", {"200": "AnalyticsAnswer"}),
    ("GET", "/questions"): (
        "list_analytics_questions",
        {"200": "Page_AnalyticsQuestionSummary_"},
    ),
    ("GET", "/pins"): ("list_analytics_pins", {"200": "AnalyticsPin[]"}),
    ("POST", "/pins"): ("create_analytics_pin", {"200": "AnalyticsPin", "201": "AnalyticsPin"}),
    ("DELETE", "/pins/{pin_id}"): ("delete_analytics_pin", {"204": None}),
}
BODIES: Final[dict[tuple[str, str], Any]] = {
    ("POST", "/questions"): {"question": "How many people joined each month this year?"},
    ("POST", "/pins"): {"query_id": str(uuid.uuid4())},
}
LET_IN: Final = {(503, "urn:verve:problem:service-unavailable")}
QUESTIONS_AN_HOUR: Final = 30


def person(role: Role) -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)


def body_name(schema: dict[str, Any]) -> str | None:
    if "$ref" in schema:
        return str(schema["$ref"]).rsplit("/", 1)[-1]
    if schema.get("type") == "array":
        return f"{body_name(schema['items'])}[]"
    return None


def successes(operation: dict[str, Any]) -> dict[str, str | None]:
    return {
        code: body_name(body.get("content", {}).get("application/json", {}).get("schema", {}))
        for code, body in operation["responses"].items()
        if code.startswith("2")
    }


async def call(
    client: httpx.AsyncClient, method: str, path: str, headers: dict[str, str]
) -> httpx.Response:
    url = PREFIX + path.format(pin_id=uuid.uuid4())
    return await client.request(method, url, headers=headers, json=BODIES.get((method, path)))


def test_every_route_has_its_final_path_name_and_response_model(app: FastAPI) -> None:
    schema = app.openapi()
    found = {
        (method.upper(), path.removeprefix(PREFIX)): (
            operation["operationId"],
            successes(operation),
        )
        for path, item in schema["paths"].items()
        if path.startswith(f"{PREFIX}/")
        for method, operation in item.items()
    }

    assert found == ROUTES
    assert all(
        schema["paths"][PREFIX + path][method.lower()]["tags"] == ["analytics"]
        for method, path in ROUTES
    )


def test_the_chart_shapes_are_shared_components(app: FastAPI) -> None:
    components = app.openapi()["components"]["schemas"]

    assert {"ChartSpec", "ChartType", "ResultColumn"} <= set(components)
    assert components["ChartType"]["enum"] == [
        "kpi",
        "bar",
        "line",
        "area",
        "stacked_bar",
        "pie",
        "table",
    ]


async def test_every_route_needs_a_signed_in_person(client: httpx.AsyncClient) -> None:
    for method, path in ROUTES:
        assert (await call(client, method, path, {})).status_code == 401, (method, path)


@pytest.mark.parametrize("role", list(Role))
async def test_managers_hr_and_admins_are_let_in_and_employees_are_not(
    app: FastAPI, client: httpx.AsyncClient, role: Role
) -> None:
    caller = person(role)
    allowed = has_permission(caller, Permission.ANALYTICS_QUERY)

    for method, path in ROUTES:
        response = await call(client, method, path, bearer(app, caller))
        if allowed and (method, path) == ("GET", "/catalogue"):
            assert response.status_code == 200, (method, path)
        elif allowed:
            assert (response.status_code, response.json()["type"]) in LET_IN, (method, path)
        else:
            assert response.status_code == 403, (method, path)
    assert allowed is (role is not Role.EMPLOYEE)


async def test_asking_is_rate_limited_per_person(app: FastAPI, client: httpx.AsyncClient) -> None:
    arjun, meera = bearer(app, person(Role.MANAGER)), bearer(app, person(Role.HR))

    statuses = [
        (await call(client, "POST", "/questions", arjun)).status_code
        for _ in range(QUESTIONS_AN_HOUR + 1)
    ]

    assert 429 not in statuses[:QUESTIONS_AN_HOUR]
    assert statuses[QUESTIONS_AN_HOUR] == 429
    assert (await call(client, "POST", "/questions", meera)).status_code != 429


def test_a_question_is_one_to_five_hundred_characters_trimmed() -> None:
    assert AnalyticsQuestion.model_validate({"question": "  Leavers?  "}).question == "Leavers?"
    assert len(AnalyticsQuestion.model_validate({"question": "x" * 500}).question) == 500
    for wrong in ({"question": "   "}, {"question": "x" * 501}, {"question": "x", "sql": "x"}):
        with pytest.raises(ValidationError):
            AnalyticsQuestion.model_validate(wrong)


def test_a_pin_names_the_question_it_keeps() -> None:
    query_id = uuid.uuid4()

    assert AnalyticsPinCreate.model_validate({"query_id": str(query_id)}).query_id == query_id
    with pytest.raises(ValidationError):
        AnalyticsPinCreate.model_validate({"query_id": str(query_id), "title": "Leavers"})
