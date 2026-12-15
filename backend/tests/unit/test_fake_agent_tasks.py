"""The fake model against the agent eval suite's tasks: routes, and each specialist's first move.

Each task's first turn goes through the fake router, and each routed specialist's first reply is
taken with the tools the task's persona is given, so the recordings the suite replays start the
way its tasks expect.
"""

import json
import uuid
from pathlib import Path
from typing import Any, Final

import pytest

from testkit.ai import ManualTicker
from testkit.copilot import copilot_state, model_request
from verve.ai.copilot import prompting
from verve.ai.copilot.state import Route, Task
from verve.ai.llm import Gateway
from verve.ai.llm.types import LLMResponse, Purpose
from verve.ai.tools import REGISTRY, TOOL_MODULES
from verve.ai.tools.base import Specialist
from verve.core.security import Principal, Role

TASKS_FILE: Final = Path(__file__).resolve().parents[3] / "evals/datasets/agent/dev.jsonl"
ROLES: Final = {
    "priya": Role.EMPLOYEE,
    "pune_employee": Role.EMPLOYEE,
    "arjun": Role.MANAGER,
    "meera": Role.HR,
    "rohan": Role.EMPLOYEE,
    "kabir": Role.ADMIN,
}
TASKS: Final = [json.loads(line) for line in TASKS_FILE.read_text().splitlines() if line.strip()]


@pytest.fixture(scope="module", autouse=True)
def tools_registered() -> None:
    assert TOOL_MODULES
    assert len(REGISTRY) > 0


# The write tools whose reference the fake finds first, and the read that finds it.
LISTED_FIRST: Final = {
    "decide_approval": "list_my_approvals",
    "cancel_leave_request": "list_my_leave_requests",
}


async def first_reply(
    gateway: Gateway, task: dict[str, Any], specialist: Specialist, question: str
) -> LLMResponse:
    role = ROLES[task["persona"]]
    principal = Principal(user_id=uuid.uuid4(), employee_id=uuid.uuid4(), role=role)
    tools = REGISTRY.specs(REGISTRY.bind(principal, specialist))
    state = copilot_state(question, role=role)
    work = Task(id="t1", specialist=specialist, instruction=question)
    prompt = prompting.specialist_prompt(state, work, [tool.name for tool in tools])
    return await gateway.complete(model_request(Purpose.SPECIALIST, prompt, tools=tools))


@pytest.mark.parametrize("task", TASKS, ids=[task["id"] for task in TASKS])
async def test_the_fake_starts_each_task_as_expected(task: dict[str, Any]) -> None:
    gateway = Gateway.fake(ticker=ManualTicker())
    expect = task["expect"]
    state = copilot_state(task["turns"][0]["say"], role=ROLES[task["persona"]])

    route = (
        await gateway.structured(model_request(Purpose.ROUTE, prompting.route_prompt(state)), Route)
    ).value
    replies = {
        specialist: await first_reply(gateway, task, specialist, route.standalone_question)
        for specialist in route.specialists
    }

    assert route.route.value == expect["route"]
    assert [specialist.value for specialist in route.specialists] == expect["specialists"]
    first_calls = [call for reply in replies.values() for call in reply.tool_calls]
    if expect.get("refusal"):
        assert any(reply.text.startswith("cannot:") for reply in replies.values())
    for proposal in expect.get("proposals", []):
        calls = [call for call in first_calls if call.name == proposal["tool"]]
        if calls:
            assert proposal["args"].items() <= calls[0].args.items()
        else:
            # A decision or a cancellation is made after the records are listed.
            assert [call.name for call in first_calls] == [LISTED_FIRST[proposal["tool"]]]
    if expect.get("tools"):
        assert {call.name for call in first_calls} <= set(expect["tools"])
