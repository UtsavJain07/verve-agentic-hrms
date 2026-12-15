"""The fake model's agent behaviours: routing, planning, the specialists' recipes, the answer.

Every request goes through a fake gateway with the real prompts, as the graph sends it, and every
reply is a function of the request alone.
"""

import uuid
from typing import Final

import pytest

from testkit.ai import ManualTicker
from testkit.copilot import (
    J7_MESSAGE,
    copilot_state,
    model_request,
    tool_failure,
    tool_result,
    tool_spec,
)
from verve.ai.copilot import prompting
from verve.ai.copilot.state import (
    CopilotState,
    Plan,
    Route,
    RouteKind,
    SourceKind,
    SourceRef,
    Task,
    Turn,
)
from verve.ai.llm import Gateway
from verve.ai.llm.errors import FakeScriptMissing
from verve.ai.llm.providers import fake_agent
from verve.ai.llm.providers.base import ProviderCall
from verve.ai.llm.providers.fake_chat import FakeChat, ScriptReply
from verve.ai.llm.registry import FAKE_CHAT_MODEL
from verve.ai.llm.types import (
    LLMResponse,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    StreamDelta,
    StreamEnd,
    Tier,
    ToolCall,
    ToolSpec,
)
from verve.ai.tools.base import Specialist, ToolCandidate, ToolErrorKind

LEAVE_TOOLS: Final = (
    tool_spec("request_leave", "leave_type", "start_date", "end_date", "reason"),
    tool_spec("get_leave_balances"),
    tool_spec("who_is_out", "start_date", "end_date"),
    tool_spec("list_my_approvals"),
    tool_spec("decide_approval", "approval", "decision", "note"),
    tool_spec("list_my_leave_requests"),
    tool_spec("cancel_leave_request", "request"),
    tool_spec("request_regularisation", "work_date", "check_in", "check_out"),
)
PEOPLE_TOOLS: Final = (tool_spec("find_people", "query"), tool_spec("get_person", "person"))
PAYROLL_TOOLS: Final = (tool_spec("list_my_payslips"), tool_spec("explain_payslip", "month"))


@pytest.fixture
def gateway() -> Gateway:
    return Gateway.fake(ticker=ManualTicker())


async def route(gateway: Gateway, state: CopilotState) -> Route:
    request = model_request(Purpose.ROUTE, prompting.route_prompt(state))
    return (await gateway.structured(request, Route)).value


async def specialist_turn(
    gateway: Gateway,
    message: str,
    specialist: Specialist,
    tools: tuple[ToolSpec, ...],
    messages: tuple[Message, ...] = (),
) -> LLMResponse:
    state = copilot_state(message)
    task = Task(id="t1", specialist=specialist, instruction=message)
    prompt = prompting.specialist_prompt(state, task, [tool.name for tool in tools])
    request = model_request(Purpose.SPECIALIST, prompt, tools=tools, messages=messages)
    return await gateway.complete(request)


async def answer(gateway: Gateway, prompt: PromptRef, purpose: Purpose = Purpose.SYNTHESIZE) -> str:
    pieces: list[str] = []
    final: LLMResponse | None = None
    async for piece in gateway.stream(model_request(purpose, prompt, tier=Tier.STRONG)):
        if isinstance(piece, StreamDelta):
            pieces.append(piece.text)
        elif isinstance(piece, StreamEnd):
            final = piece.response
    assert final is not None
    assert "".join(pieces) == final.text
    return final.text


# Routing.


@pytest.mark.parametrize(
    ("message", "kind", "specialists"),
    [
        (J7_MESSAGE, RouteKind.SINGLE, ["time"]),
        ("How many sick days do I have left?", RouteKind.SINGLE, ["time"]),
        ("Show my payslip for September", RouteKind.SINGLE, ["payroll"]),
        ("Which interviews do I have this week?", RouteKind.SINGLE, ["recruiting"]),
        ("Who is the manager of the design team?", RouteKind.SINGLE, ["people"]),
        ("What's the dress code?", RouteKind.SINGLE, ["knowledge"]),
        (
            "Who is out next week and what's the on-call policy?",
            RouteKind.MULTI,
            ["time", "knowledge"],
        ),
        (
            "My payslip, my leave balance and my goals",
            RouteKind.MULTI,
            ["time", "payroll", "people"],
        ),
        ("hello", RouteKind.DIRECT, []),
        ("Thanks a lot!", RouteKind.DIRECT, []),
        ("What can you do?", RouteKind.DIRECT, []),
    ],
)
async def test_route_follows_the_keyword_table(
    gateway: Gateway, message: str, kind: RouteKind, specialists: list[str]
) -> None:
    decided = await route(gateway, copilot_state(message))

    assert decided.route is kind
    assert [specialist.value for specialist in decided.specialists] == specialists
    assert decided.needs_plan is (kind is RouteKind.MULTI)
    assert decided.standalone_question == message


def test_the_longest_phrase_wins_at_a_place() -> None:
    # "who is out" is about time, not the people specialist's "who is".
    assert fake_agent.route_specialists("Who is out tomorrow?")[0] == ["time"]
    assert fake_agent.route_specialists("Who is Asha Rao?")[0] == ["people"]
    assert fake_agent.route_specialists("Can I regularise last Monday?")[0] == [
        "time",
        "knowledge",
    ]


def test_at_most_three_specialists_are_routed() -> None:
    specialists, _ = fake_agent.route_specialists("leave, payslip, interview, policy and my goals")

    assert specialists == ["time", "payroll", "recruiting"]


@pytest.mark.parametrize("opening", ["and", "what about", "also"])
async def test_a_follow_up_gets_the_previous_question(gateway: Gateway, opening: str) -> None:
    previous = Turn(question="How many casual leaves do I have?", answer="You have 6 [1].")
    message = f"{opening} sick leave?"

    decided = await route(gateway, copilot_state(message, last_turn=previous))

    assert decided.standalone_question == f"{previous.question} {message}"
    assert decided.specialists == [Specialist.TIME]


async def test_a_question_that_is_not_a_follow_up_stands_alone(gateway: Gateway) -> None:
    previous = Turn(question="How many casual leaves do I have?", answer="You have 6 [1].")

    decided = await route(gateway, copilot_state("Show my payslip", last_turn=previous))

    assert decided.standalone_question == "Show my payslip"


# Planning.


async def test_plan_gives_one_task_per_routed_specialist(gateway: Gateway) -> None:
    question = "Who is out next week and what's the on-call policy?"
    state = copilot_state(question)
    decided = await route(gateway, state)
    request = model_request(Purpose.PLAN, prompting.plan_prompt(state, decided), tier=Tier.STRONG)

    plan = (await gateway.structured(request, Plan)).value

    assert plan.tasks == [
        Task(id="t1", specialist=Specialist.TIME, instruction=question),
        Task(id="t2", specialist=Specialist.KNOWLEDGE, instruction=question),
    ]


# The specialists.


async def test_j7_asks_for_casual_leave_on_thursday_and_friday(gateway: Gateway) -> None:
    reply = await specialist_turn(gateway, J7_MESSAGE, Specialist.TIME, LEAVE_TOOLS)

    assert reply.finish_reason == "tool_calls"
    assert reply.tool_calls == [
        ToolCall(
            id="call_1",
            name="request_leave",
            args={
                "leave_type": "CL",
                "start_date": "2026-10-29",
                "end_date": "2026-10-30",
                "reason": "Requested in Vera",
            },
        )
    ]


async def test_a_specialist_is_done_once_its_recipe_ran(gateway: Gateway) -> None:
    first = await specialist_turn(
        gateway, "How many casual leaves do I have?", Specialist.TIME, LEAVE_TOOLS
    )
    result = tool_result("get_leave_balances", "Casual leave: 6 of 12 days left")
    rounds = (
        prompting.tool_calls_message(first.text, first.tool_calls),
        prompting.tool_result_message("call_1", result),
    )

    second = await specialist_turn(
        gateway, "How many casual leaves do I have?", Specialist.TIME, LEAVE_TOOLS, rounds
    )

    assert [call.name for call in first.tool_calls] == ["get_leave_balances"]
    assert second.text == "done"
    assert second.tool_calls == []


async def test_who_is_out_next_week_reads_monday_to_friday(gateway: Gateway) -> None:
    reply = await specialist_turn(gateway, "Who is out next week?", Specialist.TIME, LEAVE_TOOLS)

    assert reply.tool_calls[0].name == "who_is_out"
    assert reply.tool_calls[0].args == {"start_date": "2026-11-02", "end_date": "2026-11-06"}


async def test_approving_by_name_finds_the_approval_then_decides(gateway: Gateway) -> None:
    message = "Approve Ravi Kumar's leave"
    first = await specialist_turn(gateway, message, Specialist.TIME, LEAVE_TOOLS)
    listed = tool_result(
        "list_my_approvals",
        "APR-0012 Leave request from Meena Iyer, Mon 2 Nov 2026\n"
        "APR-0013 Leave request from Ravi Kumar, Thu 29 Oct 2026",
    )
    rounds = (
        prompting.tool_calls_message(first.text, first.tool_calls),
        prompting.tool_result_message("call_1", listed),
    )

    second = await specialist_turn(gateway, message, Specialist.TIME, LEAVE_TOOLS, rounds)

    assert [call.name for call in first.tool_calls] == ["list_my_approvals"]
    assert second.tool_calls[0].name == "decide_approval"
    assert second.tool_calls[0].args == {"approval": "APR-0013", "decision": "approve"}


async def test_regularisation_reads_the_day_and_the_times(gateway: Gateway) -> None:
    reply = await specialist_turn(
        gateway,
        "Regularise my attendance for 23 Oct: check in 9:30 am, check out 6 pm",
        Specialist.TIME,
        LEAVE_TOOLS,
    )

    assert reply.tool_calls[0].name == "request_regularisation"
    assert reply.tool_calls[0].args == {
        "work_date": "2026-10-23",
        "check_in": "09:30",
        "check_out": "18:00",
    }


async def test_leave_without_dates_asks_for_them(gateway: Gateway) -> None:
    reply = await specialist_turn(gateway, "Apply sick leave", Specialist.TIME, LEAVE_TOOLS)

    assert reply.tool_calls == []
    assert reply.text.startswith("ask:")


async def test_a_month_explains_that_payslip(gateway: Gateway) -> None:
    named = await specialist_turn(
        gateway, "Explain my payslip for September", Specialist.PAYROLL, PAYROLL_TOOLS
    )
    unnamed = await specialist_turn(gateway, "Show my payslips", Specialist.PAYROLL, PAYROLL_TOOLS)

    assert named.tool_calls[0].args == {"month": "2026-09"}
    assert unnamed.tool_calls[0].name == "list_my_payslips"


async def test_a_person_by_name_is_found_then_read(gateway: Gateway) -> None:
    message = "Who is Ravi Kumar?"
    first = await specialist_turn(gateway, message, Specialist.PEOPLE, PEOPLE_TOOLS)
    found = tool_result("find_people", "EMP-0042 Ravi Kumar, Engineer, Platform")
    rounds = (
        prompting.tool_calls_message(first.text, first.tool_calls),
        prompting.tool_result_message("call_1", found),
    )

    second = await specialist_turn(gateway, message, Specialist.PEOPLE, PEOPLE_TOOLS, rounds)

    assert first.tool_calls[0].args == {"query": "Ravi Kumar"}
    assert second.tool_calls[0].args == {"person": "EMP-0042"}


async def test_an_ambiguous_result_asks_with_the_candidates(gateway: Gateway) -> None:
    message = "Who is Ravi?"
    first = await specialist_turn(gateway, message, Specialist.PEOPLE, PEOPLE_TOOLS)
    ambiguous = tool_failure(
        "get_person",
        ToolErrorKind.AMBIGUOUS,
        "Several people match.",
        candidates=(
            ToolCandidate(code="EMP-0042", name="Ravi Kumar"),
            ToolCandidate(code="EMP-0077", name="Ravi Shah"),
        ),
    )
    rounds = (
        prompting.tool_calls_message(first.text, first.tool_calls),
        prompting.tool_result_message("call_1", ambiguous),
    )

    second = await specialist_turn(gateway, message, Specialist.PEOPLE, PEOPLE_TOOLS, rounds)

    assert second.text == "ask: Ravi Kumar (EMP-0042); Ravi Shah (EMP-0077)"
    assert second.tool_calls == []


async def test_a_refused_call_or_a_missing_tool_answers_cannot(gateway: Gateway) -> None:
    refused = tool_failure("who_is_out", ToolErrorKind.NOT_PERMITTED, "Not allowed.")
    first = await specialist_turn(gateway, "Who is out tomorrow?", Specialist.TIME, LEAVE_TOOLS)
    rounds = (
        prompting.tool_calls_message(first.text, first.tool_calls),
        prompting.tool_result_message("call_1", refused),
    )

    after_refusal = await specialist_turn(
        gateway, "Who is out tomorrow?", Specialist.TIME, LEAVE_TOOLS, rounds
    )
    without_tool = await specialist_turn(
        gateway, "Who is out tomorrow?", Specialist.TIME, (tool_spec("get_leave_balances"),)
    )

    assert after_refusal.text == "cannot: who_is_out"
    assert without_tool.text == "cannot: who_is_out"


async def test_the_knowledge_specialist_searches_the_policies(gateway: Gateway) -> None:
    reply = await specialist_turn(
        gateway,
        "What's the on-call policy?",
        Specialist.KNOWLEDGE,
        (tool_spec("search_policies", "query"),),
    )

    assert reply.tool_calls[0].args == {"query": "What's the on-call policy?"}


# The answer.


SOURCES: Final = (
    SourceRef(
        n=1,
        kind=SourceKind.TOOL,
        title="Leave balances",
        text="Casual leave: 6 of 12 days left.\nSick leave: 8 of 8 days left.",
    ),
    SourceRef(
        n=2,
        kind=SourceKind.PASSAGE,
        title="On-call policy: Allowance",
        text='<data kind="passage">Engineers on call are paid an allowance. The allowance is '
        "1,500 rupees a week. Swaps need a manager's approval.</data>",
    ),
)
PROPOSAL: Final = SourceRef(
    n=3,
    kind=SourceKind.TOOL,
    title="Proposed action",
    text="Casual leave from Thu 29 Oct 2026 to Fri 30 Oct 2026, 2 working days.",
)


async def test_the_answer_cites_one_sentence_per_source(gateway: Gateway) -> None:
    state = copilot_state("How much is the allowance a week?")
    prompt = prompting.synthesize_prompt(
        state, question=state.message, sources=[*SOURCES, PROPOSAL]
    )

    text = await answer(gateway, prompt)

    assert text == (
        "Casual leave: 6 of 12 days left [1]. The allowance is 1,500 rupees a week [2]. "
        "I prepared casual leave from Thu 29 Oct 2026 to Fri 30 Oct 2026, 2 working days [3]. "
        "Approve, edit or reject it below."
    )


async def test_released_and_withheld_sentences_are_left_out(gateway: Gateway) -> None:
    state = copilot_state("How much is the allowance a week?")
    prompt = prompting.synthesize_prompt(
        state,
        question=state.message,
        sources=[*SOURCES, PROPOSAL],
        released=["Casual leave: 6 of 12 days left [1]."],
        feedback="withheld: The allowance is 1,500 rupees a week [2].",
    )

    text = await answer(gateway, prompt)

    assert text == (
        "I prepared casual leave from Thu 29 Oct 2026 to Fri 30 Oct 2026, 2 working days [3]. "
        "Approve, edit or reject it below."
    )


async def test_notes_and_no_sources(gateway: Gateway) -> None:
    state = copilot_state("Who is out tomorrow?")
    with_notes = prompting.synthesize_prompt(
        state, question=state.message, sources=[], notes=["cannot: who_is_out"]
    )
    empty = prompting.synthesize_prompt(state, question=state.message, sources=[])

    assert await answer(gateway, with_notes) == fake_agent.CANNOT_SENTENCE
    assert await answer(gateway, empty) == fake_agent.NOTHING_FOUND


async def test_a_direct_answer_has_no_number(gateway: Gateway) -> None:
    state = copilot_state("hello")
    for intent in fake_agent.DIRECT_ANSWERS:
        text = await answer(gateway, prompting.direct_prompt(state, intent), Purpose.ANSWER)

        assert text == fake_agent.DIRECT_ANSWERS[intent]
        assert not any(character.isdigit() for character in text)


# The reply as a whole.


def provider_call(state: CopilotState) -> ProviderCall:
    request = model_request(Purpose.ROUTE, prompting.route_prompt(state))
    messages = (Message(role=MessageRole.USER, content=prompting.compact_state(state)),)
    return ProviderCall(request=request, model=FAKE_CHAT_MODEL, messages=messages)


def test_a_reply_is_a_function_of_the_request() -> None:
    state = copilot_state(J7_MESSAGE)
    other_run = state.model_copy(update={"run_id": uuid.uuid4(), "thread_id": uuid.uuid4()})

    first = fake_agent.reply(provider_call(state))

    assert fake_agent.reply(provider_call(other_run)) == first
    # 1.3 tokens a word, rounded up.
    assert first.usage.output_tokens == -(-len(first.text.split()) * 13 // 10)


def test_only_the_assistants_prompts_are_answered() -> None:
    state = copilot_state("hello")
    call = provider_call(state)
    other = ProviderCall(
        request=call.request.model_copy(
            update={"prompt": PromptRef(id="copilot.unknown", version=1)}
        ),
        model=FAKE_CHAT_MODEL,
        messages=call.messages,
    )

    assert fake_agent.answers(call)
    with pytest.raises(FakeScriptMissing):
        fake_agent.reply(other)


async def test_a_script_still_wins_over_the_behaviours() -> None:
    scripted = ScriptReply(tool_calls=(ToolCall(id="call_1", name="get_leave_balances"),))
    chat = FakeChat(scripts={Purpose.SPECIALIST: [scripted]})
    state = copilot_state("Show my payslips")
    task = Task(id="t1", specialist=Specialist.PAYROLL, instruction=state.message)
    request = model_request(
        Purpose.SPECIALIST,
        prompting.specialist_prompt(state, task, ["list_my_payslips"]),
        tools=PAYROLL_TOOLS,
    )
    call = ProviderCall(request=request, model=FAKE_CHAT_MODEL, messages=())

    reply = await chat.chat(call)

    assert reply.tool_calls == (ToolCall(id="call_1", name="get_leave_balances"),)
    assert reply.finish_reason == "tool_calls"
