"""The quality pages' routes and the AI usage history: paths, names, models and access checks.

HR and admins (`ai.quality.read`) use every route; managers and employees none. Every route reads
the database, so without one it answers 503 once the caller is let in, and the caller is checked
before anything else. What the routes answer, empty pages and malformed ids included, is
`integration/test_quality_api.py`'s.
"""

import uuid
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI

from testkit import bearer
from verve.core.permissions import Permission, has_permission
from verve.core.security import Principal, Role

PREFIX: Final = "/api/v1/admin/quality"
HISTORY: Final = "/api/v1/admin/ai-usage/history"
RUN_ID: Final = "2026-12-25-rag-test-live-0123abcd"
# (method, path) -> (route name, success statuses with their bodies)
ROUTES: Final = {
    ("GET", "/overview"): ("get_quality_overview", {"200": "QualityOverview"}),
    ("GET", "/runs"): ("list_eval_runs", {"200": "Page_EvalRunSummary_"}),
    ("GET", "/runs/{run_id}"): ("get_eval_run", {"200": "EvalRunDetail"}),
    ("GET", "/runs/{run_id}/results"): ("list_eval_results", {"200": "Page_EvalResult_"}),
    ("GET", "/redteam"): ("get_redteam_matrix", {"200": "RedteamMatrix"}),
    ("GET", "/fairness"): ("get_fairness_view", {"200": "FairnessView"}),
    ("GET", "/guardrails"): ("get_guardrail_summary", {"200": "GuardrailSummary"}),
    ("GET", "/judge"): ("get_judge_agreement", {"200": "JudgeCard"}),
}


def person(role: Role) -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)


def body_name(schema: dict[str, Any]) -> str | None:
    if "$ref" in schema:
        return str(schema["$ref"]).rsplit("/", 1)[-1]
    return None


def successes(operation: dict[str, Any]) -> dict[str, str | None]:
    return {
        code: body_name(body.get("content", {}).get("application/json", {}).get("schema", {}))
        for code, body in operation["responses"].items()
        if code.startswith("2")
    }


async def call(
    client: httpx.AsyncClient, path: str, headers: dict[str, str], **params: Any
) -> httpx.Response:
    return await client.get(PREFIX + path.format(run_id=RUN_ID), headers=headers, params=params)


def test_every_quality_route_has_its_final_path_name_and_response_model(app: FastAPI) -> None:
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
        schema["paths"][PREFIX + path][method.lower()]["tags"] == ["admin"]
        for method, path in ROUTES
    )


def test_the_history_route_has_its_final_name_and_response_model(app: FastAPI) -> None:
    operation = app.openapi()["paths"][HISTORY]["get"]

    assert operation["operationId"] == "get_ai_usage_history"
    assert successes(operation) == {"200": "AiUsageHistory"}
    (days,) = operation["parameters"]
    assert days["name"] == "days"
    assert (days["schema"]["minimum"], days["schema"]["maximum"]) == (1, 90)
    assert days["schema"]["default"] == 14


async def test_every_route_needs_a_signed_in_person(client: httpx.AsyncClient) -> None:
    for _, path in ROUTES:
        assert (await call(client, path, {})).status_code == 401, path
    assert (await client.get(HISTORY)).status_code == 401


@pytest.mark.parametrize("role", list(Role))
async def test_hr_and_admins_are_let_in_and_others_are_not(
    app: FastAPI, client: httpx.AsyncClient, role: Role
) -> None:
    caller = person(role)
    headers = bearer(app, caller)
    allowed = has_permission(caller, Permission.AI_QUALITY_READ)

    for route in ROUTES:
        status = (await call(client, route[1], headers)).status_code
        assert status == (503 if allowed else 403), route
    history = await client.get(HISTORY, headers=headers)
    assert history.status_code == (503 if allowed else 403)
    assert allowed is (role in {Role.HR, Role.ADMIN})


async def test_the_caller_is_checked_before_the_run_id_and_the_days(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    hr, employee = bearer(app, person(Role.HR)), bearer(app, person(Role.EMPLOYEE))
    wrong_run = f"{PREFIX}/runs/not-a-run"

    assert (await client.get(wrong_run, headers=employee)).status_code == 403
    assert (await call(client, "/guardrails", employee, days=31)).status_code == 403
    # Let in, HR reaches the database, which these tests do not have.
    assert (await call(client, "/guardrails", hr, days=14)).status_code == 503
