"""The fake model's analytics behaviours: the router's analytics words and the specialist's recipe.

Analytics comes first in the keyword table; its specialist asks `ask_data` the task's question,
or opens the dashboard the task names, and is done after one result.
"""

from typing import Final

import pytest

from testkit.ai import ManualTicker
from testkit.copilot import copilot_state, model_request, tool_failure, tool_result, tool_spec
from verve.ai.copilot import prompting
from verve.ai.copilot.state import Route, RouteKind, Task
from verve.ai.llm import Gateway
from verve.ai.llm.providers import fake_agent
from verve.ai.llm.types import LLMResponse, Message, Purpose, ToolCall, ToolSpec
from verve.ai.tools.base import Specialist, ToolErrorKind
from verve.core.security import Role

ANALYTICS_TOOLS: Final = (tool_spec("ask_data", "question"), tool_spec("get_dashboard", "name"))
ATTRITION: Final = "Attrition by department, last two quarters"


@pytest.fixture
def gateway() -> Gateway:
    return Gateway.fake(ticker=ManualTicker())


async def route(gateway: Gateway, message: str) -> Route:
    state = copilot_state(message, role=Role.MANAGER)
    request = model_request(Purpose.ROUTE, prompting.route_prompt(state))
    return (await gateway.structured(request, Route)).value


async def analytics_turn(
    gateway: Gateway,
    message: str,
    messages: tuple[Message, ...] = (),
    tools: tuple[ToolSpec, ...] = ANALYTICS_TOOLS,
) -> LLMResponse:
    state = copilot_state(message, role=Role.MANAGER)
    task = Task(id="t1", specialist=Specialist.ANALYTICS, instruction=message)
    prompt = prompting.specialist_prompt(state, task, [tool.name for tool in tools])
    request = model_request(Purpose.SPECIALIST, prompt, tools=tools, messages=messages)
    return await gateway.complete(request)


def test_analytics_comes_first_in_the_keyword_table() -> None:
    assert fake_agent.ROUTE_KEYWORDS[0][0] == "analytics"


@pytest.mark.parametrize(
    ("message", "kind", "specialists"),
    [
        (ATTRITION, RouteKind.SINGLE, ["analytics"]),
        ("Headcount by location per month", RouteKind.SINGLE, ["analytics"]),
        ("Show the hiring funnel", RouteKind.SINGLE, ["analytics"]),
        ("Leave utilisation by department", RouteKind.SINGLE, ["analytics"]),
        ("Chart the leavers over the last 6 months", RouteKind.SINGLE, ["analytics"]),
        ("Payroll cost by department, last quarter", RouteKind.SINGLE, ["analytics"]),
        ("Plot WFH days per month", RouteKind.SINGLE, ["analytics"]),
        ("Attendance trend by month", RouteKind.MULTI, ["analytics", "time"]),
        (
            "Attrition by department and the on-call policy",
            RouteKind.MULTI,
            ["analytics", "knowledge"],
        ),
        ("How many casual leave days do I have left?", RouteKind.SINGLE, ["time"]),
        ("Who is the manager of the design team?", RouteKind.SINGLE, ["people"]),
        ("Show my leave for the last two weeks", RouteKind.SINGLE, ["time"]),
    ],
)
async def test_the_analytics_words_route_to_the_analytics_specialist(
    gateway: Gateway, message: str, kind: RouteKind, specialists: list[str]
) -> None:
    decided = await route(gateway, message)

    assert decided.route is kind
    assert [specialist.value for specialist in decided.specialists] == specialists


@pytest.mark.parametrize(
    "message", ["over the last 2 quarters", "in the last three months", "the last twelve months"]
)
def test_a_number_in_last_n_quarters_or_months_is_any_number(message: str) -> None:
    assert fake_agent.route_specialists(message)[0] == ["analytics"]


async def test_the_specialist_asks_the_task_s_question(gateway: Gateway) -> None:
    reply = await analytics_turn(gateway, ATTRITION)

    assert reply.tool_calls == [
        ToolCall(id="call_1", name="ask_data", args={"question": ATTRITION})
    ]


@pytest.mark.parametrize(
    ("message", "name"),
    [
        ("Show me the hiring funnel dashboard", "hiring_funnel"),
        ("Open the payroll cost dashboard", "payroll_cost"),
        ("The headcount dashboard, please", "headcount"),
        ("Show the attrition dashboard", "attrition"),
        ("Show the attendance dashboard", "attendance"),
        ("Show the leave utilisation dashboard", "leave_utilisation"),
    ],
)
async def test_a_named_dashboard_is_opened_without_a_question(
    gateway: Gateway, message: str, name: str
) -> None:
    reply = await analytics_turn(gateway, message)

    assert reply.tool_calls == [ToolCall(id="call_1", name="get_dashboard", args={"name": name})]


async def test_the_specialist_is_done_after_one_result(gateway: Gateway) -> None:
    first = await analytics_turn(gateway, ATTRITION)
    result = tool_result("ask_data", "Engineering: 1 leaver\nFinance: 1 leaver")
    rounds = (
        prompting.tool_calls_message(first.text, first.tool_calls),
        prompting.tool_result_message("call_1", result),
    )

    second = await analytics_turn(gateway, ATTRITION, rounds)

    assert (second.text, second.tool_calls) == ("done", [])


async def test_a_failed_question_ends_the_task(gateway: Gateway) -> None:
    first = await analytics_turn(gateway, ATTRITION)
    failed = tool_failure("ask_data", ToolErrorKind.DOMAIN, "The SQL failed twice.")
    rounds = (
        prompting.tool_calls_message(first.text, first.tool_calls),
        prompting.tool_result_message("call_1", failed),
    )

    second = await analytics_turn(gateway, ATTRITION, rounds)

    assert (second.text, second.tool_calls) == ("done", [])


async def test_without_the_analytics_tools_the_specialist_cannot(gateway: Gateway) -> None:
    reply = await analytics_turn(gateway, ATTRITION, tools=())

    assert reply.text == "cannot: ask_data"
