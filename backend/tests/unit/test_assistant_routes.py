"""The assistant's routes: their paths, names and response models, and what needs no database.

Every route has its final shape and needs a signed-in person, and a message is 1 to 1,000
characters. What the routes do with conversations and runs is tested against the
database in the integration tests.
"""

import uuid
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from testkit import bearer
from verve.ai.copilot.schemas import RunCreate
from verve.core.security import Principal, Role

PREFIX: Final = "/api/v1/copilot"
# (method, path) -> (route name, success status, success body's component)
ROUTES: Final = {
    ("POST", "/threads"): ("start_thread", "201", "ThreadStarted"),
    ("GET", "/threads"): ("list_threads", "200", "Page_ThreadSummary_"),
    ("GET", "/threads/{thread_id}"): ("get_thread", "200", "Thread"),
    ("DELETE", "/threads/{thread_id}"): ("delete_thread", "204", None),
    ("POST", "/threads/{thread_id}/runs"): ("start_run", "202", "Run"),
    ("GET", "/runs"): ("list_runs", "200", "Page_CopilotRunSummary_"),
    ("GET", "/runs/{run_id}"): ("get_run", "200", "RunDetail"),
    ("GET", "/runs/{run_id}/events"): ("stream_run_events", "200", "RunEvent"),
    ("POST", "/runs/{run_id}/decisions"): ("decide_run_actions", "200", "Run"),
    ("POST", "/runs/{run_id}/cancel"): ("cancel_run", "200", "Run"),
    ("POST", "/runs/{run_id}/resume"): ("resume_run", "202", "Run"),
    ("POST", "/runs/{run_id}/replay"): ("replay_run", "202", "Run"),
    ("POST", "/runs/{run_id}/feedback"): ("give_run_feedback", "200", "RunFeedback"),
    ("GET", "/suggestions"): ("list_suggestions", "200", "Suggestions"),
}
RUN_EVENT_TYPES: Final = {
    "run.queued",
    "run.started",
    "run.interrupted",
    "node.started",
    "node.completed",
    "tool.called",
    "tool.returned",
    "citation",
    "answer.delta",
    "guard.flagged",
    "approval.required",
    "action.executed",
    "run.completed",
    "run.failed",
    "run.cancelled",
    "chart",
    "degraded",
    "feedback.recorded",
}


def person(role: Role = Role.EMPLOYEE) -> Principal:
    return Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)


def success(operation: dict[str, Any]) -> tuple[str, str | None]:
    """The operation's success status and the component its body refers to."""
    ((status, response),) = [
        (code, body) for code, body in operation["responses"].items() if code.startswith("2")
    ]
    content = response.get("content", {})
    media = content.get("application/json") or content.get("text/event-stream") or {}
    ref = media.get("schema", {}).get("$ref")
    return status, None if ref is None else ref.rsplit("/", 1)[-1]


def test_every_route_has_its_final_path_name_and_response_model(app: FastAPI) -> None:
    schema = app.openapi()
    found = {
        (method.upper(), path.removeprefix(PREFIX)): (operation["operationId"], *success(operation))
        for path, item in schema["paths"].items()
        if path.startswith(f"{PREFIX}/")
        for method, operation in item.items()
    }

    assert found == ROUTES
    assert all(
        schema["paths"][PREFIX + path][method.lower()]["tags"] == ["copilot"]
        for method, path in ROUTES
    )


def test_the_event_stream_is_documented_as_every_run_event(app: FastAPI) -> None:
    schema = app.openapi()
    stream = schema["paths"][f"{PREFIX}/runs/{{run_id}}/events"]["get"]
    run_event = schema["components"]["schemas"]["RunEvent"]

    assert list(stream["responses"]["200"]["content"]) == ["text/event-stream"]
    assert {parameter["name"] for parameter in stream["parameters"]} == {
        "run_id",
        "after",
        "Last-Event-ID",
    }
    assert set(run_event["discriminator"]["mapping"]) == RUN_EVENT_TYPES


def test_the_assistants_names_leave_the_existing_components_alone(app: FastAPI) -> None:
    components = app.openapi()["components"]["schemas"]

    # Payroll's run summary keeps its name; the assistant's has its own.
    assert {"period", "gross"} <= set(components["RunSummary"]["properties"])
    assert "thread_id" not in components["RunSummary"]["properties"]
    assert "thread_id" in components["CopilotRunSummary"]["properties"]
    # The policy answers' stream events keep theirs.
    assert {"AnswerDeltaEvent", "CitationEvent"} <= set(components)
    assert {"RunAnswerDeltaEvent", "RunCitationEvent"} <= set(components)


async def test_every_route_needs_a_signed_in_person(client: httpx.AsyncClient) -> None:
    for method, path in ROUTES:
        url = PREFIX + path.format(thread_id=uuid.uuid4(), run_id=uuid.uuid4())
        response = await client.request(method, url)
        assert response.status_code == 401, (method, path)


@pytest.mark.parametrize("message", ["", "x" * 1001])
def test_a_message_is_one_to_a_thousand_characters(message: str) -> None:
    assert RunCreate.model_validate({"message": "x" * 1000}).message == "x" * 1000
    with pytest.raises(ValidationError):
        RunCreate.model_validate({"message": message})


async def test_suggestions_take_only_an_app_page(app: FastAPI, client: httpx.AsyncClient) -> None:
    response = await client.get(
        f"{PREFIX}/suggestions",
        params={"page": "https://example.com"},
        headers=bearer(app, person()),
    )

    assert response.status_code == 422
