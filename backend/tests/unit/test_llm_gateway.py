"""The gateway on the fake provider: requests, answers, streams, vectors, scores and its errors."""

import json
import math
import uuid
from datetime import date
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from pydantic import BaseModel, SecretStr, ValidationError

from testkit import LogCapture
from testkit.ai import ManualTicker, fake_gateway, prompt, prompts_with
from verve.ai.llm import (
    BudgetClass,
    BudgetExceeded,
    BudgetScope,
    CallContext,
    CassetteMiss,
    DeadlineExceeded,
    EmbedKind,
    FakeScriptMissing,
    Gateway,
    GatewayError,
    LLMRequest,
    Message,
    MessageRole,
    ModelOutputError,
    PromptError,
    PromptRef,
    ProviderUnavailable,
    Purpose,
    QuotaExhausted,
    StructuredOutputError,
    Tier,
    gateway_from_settings,
)
from verve.ai.llm import gateway as gateway_module
from verve.ai.llm.budgets import RunBudget
from verve.ai.llm.cassettes import chat_files, read_chat_file
from verve.ai.llm.faults import Fault, FaultKind
from verve.ai.llm.gateway import GatewayParts
from verve.ai.llm.ledger import CallOperation, CallStatus, CassetteUse, ErrorClass, MemoryUsageSink
from verve.ai.llm.prompts import PromptRegistry
from verve.ai.llm.providers.fake_chat import NOT_COVERED, FakeChat, ScriptReply
from verve.ai.llm.providers.fake_vectors import FakeEmbedder, FakeReranker
from verve.ai.llm.providers.groq import GroqChat
from verve.ai.llm.registry import FAKE_EMBED_MODEL, FAKE_RERANK_MODEL, load_registry
from verve.ai.llm.types import StreamDelta, StreamEnd, ToolCall, ToolSpec
from verve.core.config import AppProfile, LlmMode, RecordSource, Settings

SOURCES: Final = (
    '<source id="1" title="Leave policy" version="v2" section="Sick leave">Sick leave is 12 days '
    "a year. Unused sick leave can be carried forward up to 30 days.</source>\n"
    '<source id="2" title="Payroll FAQ" version="v1" section="Pay day">Salaries are paid on the '
    "last working day of the month.</source>"
)
CALL: Final = CallContext(purpose=Purpose.RETRIEVE, budget_class=BudgetClass.INTERACTIVE)
PROMPTS: Final = prompts_with(
    prompt(
        "test.answer",
        tier="strong",
        variables=("question", "sources"),
        user="Question: {{question}}\n\nSources:\n{{sources}}",
    ),
    prompt("test.rewrite", purpose="rewrite", variables=("question",)),
    prompt("test.plain", system="Answer only from the sources."),
    prompt("test.probe", purpose="ground"),
)
ANCHOR: Final = date(2026, 10, 26)


def gateway(**options: Any) -> Gateway:
    return Gateway.fake(prompts=PROMPTS, **options)


def answer_request(question: str, **values: Any) -> LLMRequest:
    return LLMRequest(
        purpose=Purpose.ANSWER,
        tier=Tier.STRONG,
        prompt=PromptRef(
            id="test.answer",
            version=1,
            variables={"question": question, "sources": SOURCES},
        ),
        budget_class=BudgetClass.INTERACTIVE,
        **values,
    )


def request_for(purpose: Purpose, **values: Any) -> LLMRequest:
    fields: dict[str, Any] = {"tier": Tier.FAST, "budget_class": BudgetClass.EVAL, **values}
    return LLMRequest(purpose=purpose, prompt=PromptRef(id="test.probe", version=1), **fields)


class Verdict(BaseModel):
    supported: bool


@pytest.fixture
def test_prompts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gateways built from settings read this module's prompts instead of the package's."""
    monkeypatch.setattr(PromptRegistry, "load", lambda *_args, **_kwargs: PROMPTS)


def settings_for(tmp_path: Path, mode: LlmMode, **values: Any) -> Settings:
    return Settings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        app_anchor_date=ANCHOR,
        llm_mode=mode,
        llm_record_source=RecordSource.FAKE,
        llm_cassette_dir=tmp_path,
        llm_cassette_suite="unit",
        **values,
    )


# Answers.


async def test_an_answer_quotes_the_best_source_and_cites_it() -> None:
    response = await gateway().complete(answer_request("Can I carry forward unused sick leave?"))

    assert response.text == "Unused sick leave can be carried forward up to 30 days [1]."
    assert (response.model, response.provider, response.cassette) == (
        "fake/extractive-v1",
        "fake",
        "none",
    )
    # Twelve words at 1.3 tokens each, rounded up.
    assert response.usage.output_tokens == 16


async def test_a_question_no_source_covers_is_not_covered() -> None:
    response = await gateway().complete(answer_request("What about calibration huddles?"))

    assert response.text == NOT_COVERED


async def test_sources_and_the_question_may_come_in_the_messages() -> None:
    request = LLMRequest(
        purpose=Purpose.ANSWER,
        tier=Tier.STRONG,
        prompt=PromptRef(id="test.plain", version=1),
        messages=[
            Message(
                role=MessageRole.USER,
                content=f"{SOURCES}\nWhen are salaries paid each month?",
            ),
        ],
        budget_class=BudgetClass.INTERACTIVE,
    )

    response = await gateway().complete(request)

    assert response.text == "Salaries are paid on the last working day of the month [2]."


async def test_a_rewrite_gives_the_question_back() -> None:
    request = LLMRequest(
        purpose=Purpose.REWRITE,
        tier=Tier.FAST,
        prompt=PromptRef(id="test.rewrite", version=1, variables={"question": "And casual?"}),
        budget_class=BudgetClass.INTERACTIVE,
    )

    assert (await gateway().complete(request)).text == "And casual?"


async def test_a_pinned_model_is_answered_by_the_fake_model() -> None:
    request = answer_request("Can I carry forward unused sick leave?").model_copy(
        update={"tier": None, "model": "openai/gpt-oss-120b"}
    )

    response = await gateway().complete(request)

    assert response.model == "fake/extractive-v1"


async def test_a_pinned_model_the_registry_does_not_list_is_a_mistake() -> None:
    request = request_for(Purpose.GROUND).model_copy(update={"tier": None, "model": "x/none"})

    with pytest.raises(ValueError, match="no chat model x/none"):
        await gateway().complete(request)


async def test_other_purposes_need_a_script() -> None:
    with pytest.raises(FakeScriptMissing, match="ground"):
        await gateway().complete(request_for(Purpose.GROUND))


async def test_a_script_answers_in_turn_then_repeats_its_last_answer() -> None:
    fake = gateway(scripts={Purpose.GROUND: ["first", "second"]})

    answers = [(await fake.complete(request_for(Purpose.GROUND))).text for _ in range(3)]

    assert answers == ["first", "second", "second"]


async def test_an_empty_script_is_no_script() -> None:
    with pytest.raises(FakeScriptMissing):
        await gateway(scripts={Purpose.GROUND: []}).complete(request_for(Purpose.GROUND))


async def test_a_script_may_answer_with_a_function_of_the_request() -> None:
    fake = gateway(scripts={Purpose.INGEST: lambda request: request.prompt.id.upper()})

    assert (await fake.complete(request_for(Purpose.INGEST))).text == "TEST.PROBE"


# Prompts.


async def test_a_prompt_the_files_do_not_hold_raises_and_writes_no_row() -> None:
    sink = MemoryUsageSink()
    request = request_for(Purpose.GROUND).model_copy(
        update={"prompt": PromptRef(id="test.missing", version=1)}
    )

    with pytest.raises(PromptError, match=r"no prompt test\.missing"):
        await gateway(sink=sink).complete(request)

    assert not sink.calls


async def test_a_prompt_of_another_version_or_with_unknown_variables_raises() -> None:
    newer = request_for(Purpose.GROUND).model_copy(
        update={"prompt": PromptRef(id="test.probe", version=2)}
    )
    extra = request_for(Purpose.GROUND).model_copy(
        update={"prompt": PromptRef(id="test.probe", version=1, variables={"x": "y"})}
    )

    with pytest.raises(PromptError, match="version 1, not 2"):
        await gateway().complete(newer)
    with pytest.raises(PromptError):
        await gateway().complete(extra)


def test_the_test_kit_gateway_reads_the_package_prompts() -> None:
    assert isinstance(fake_gateway(), Gateway)


# Streams.


async def test_a_stream_gives_the_answer_word_by_word_then_the_whole_response() -> None:
    request = answer_request("Can I carry forward unused sick leave?")

    items = [item async for item in gateway().stream(request)]

    *deltas, end = items
    assert all(isinstance(delta, StreamDelta) for delta in deltas)
    assert isinstance(end, StreamEnd)
    assert "".join(delta.text for delta in deltas if isinstance(delta, StreamDelta)) == (
        end.response.text
    )
    assert len(deltas) == len(end.response.text.split())
    assert end.response.first_token_ms is not None


async def test_a_stream_closed_early_writes_a_cancelled_row() -> None:
    sink = MemoryUsageSink()
    stream = gateway(sink=sink).stream(answer_request("Can I carry forward unused sick leave?"))

    first = await anext(stream)
    await stream.aclose()  # type: ignore[attr-defined]

    assert isinstance(first, StreamDelta)
    (row,) = sink.calls
    assert (row.operation, row.status, row.error_class) == (
        CallOperation.STREAM,
        CallStatus.ERROR,
        ErrorClass.CANCELLED,
    )
    assert row.first_token_ms is not None


async def test_a_slow_first_token_moves_the_stream_to_the_next_model() -> None:
    ticker = ManualTicker()
    sink = MemoryUsageSink()
    fake = gateway(
        ticker=ticker,
        limits=True,
        sink=sink,
        faults=[Fault(FaultKind.SLOW_FIRST_TOKEN, target="openai/gpt-oss-120b")],
    )
    request = answer_request("Can I carry forward unused sick leave?", deadline=60.0)

    items = [item async for item in fake.stream(request)]

    end = items[-1]
    assert isinstance(end, StreamEnd)
    assert (end.response.model, end.response.failover_from) == (
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-120b",
    )
    # Retried twice on the first model, each wait the first-token timeout of 15 s, then moved.
    assert end.response.retries == 2
    assert end.response.first_token_ms is not None
    assert end.response.first_token_ms >= 45_000


async def test_with_a_slow_first_token_a_whole_answer_only_comes_late() -> None:
    ticker = ManualTicker()
    fake = gateway(ticker=ticker, faults=[Fault(FaultKind.SLOW_FIRST_TOKEN)])

    response = await fake.complete(answer_request("Can I carry forward unused sick leave?"))

    assert response.latency_ms == 16_000
    assert response.retries == 0


async def test_a_stream_without_any_answer_fails_before_its_first_piece() -> None:
    fake = gateway(faults=[Fault(FaultKind.EMPTY)], ticker=ManualTicker())

    with pytest.raises(ProviderUnavailable, match="nothing usable"):
        async for _ in fake.stream(answer_request("Sick leave?")):
            pass


# Structured answers and tools.


async def test_structured_answers_are_validated_and_repaired_once() -> None:
    valid = gateway(scripts={Purpose.GROUND: ['{"supported": true}']})
    repaired = gateway(scripts={Purpose.GROUND: ["not json", '{"supported": false}']})
    sink = MemoryUsageSink()
    hopeless = gateway(scripts={Purpose.GROUND: ["not json", "still not json"]}, sink=sink)

    first = await valid.structured(request_for(Purpose.GROUND), Verdict)
    second = await repaired.structured(request_for(Purpose.GROUND), Verdict)
    with pytest.raises(StructuredOutputError):
        await hopeless.structured(request_for(Purpose.GROUND), Verdict)

    assert (first.value, first.repaired) == (Verdict(supported=True), False)
    assert (second.value, second.repaired) == (Verdict(supported=False), True)
    assert [(row.operation, row.status, row.error_class) for row in sink.calls] == [
        (CallOperation.STRUCTURED, CallStatus.OK, None),
        (CallOperation.STRUCTURED, CallStatus.ERROR, ErrorClass.INVALID_OUTPUT),
    ]


async def test_a_repair_call_carries_the_bad_answer_and_the_validation_error() -> None:
    seen: list[LLMRequest] = []

    def answer(request: LLMRequest) -> str:
        seen.append(request)
        return '{"supported": true}' if len(seen) > 1 else '{"supported": "maybe"}'

    result = await gateway(scripts={Purpose.GROUND: answer}).structured(
        request_for(Purpose.GROUND), Verdict
    )

    assert result.repaired
    bad, problem = seen[1].messages[-2:]
    assert (bad.role, bad.content) == (MessageRole.ASSISTANT, '{"supported": "maybe"}')
    assert problem.role is MessageRole.USER
    assert problem.content.startswith("Your answer did not match the schema: supported: ")
    assert problem.content.endswith("Answer again with the JSON only.")


async def test_a_bad_json_fault_is_repaired() -> None:
    fake = gateway(
        scripts={Purpose.GROUND: ['{"supported": true}']},
        faults=[Fault(FaultKind.BAD_JSON, count=1)],
    )

    result = await fake.structured(request_for(Purpose.GROUND), Verdict)

    assert (result.value, result.repaired) == (Verdict(supported=True), True)


async def test_bad_tool_arguments_are_repaired_once() -> None:
    sink = MemoryUsageSink()
    seen: list[LLMRequest] = []

    def answer(request: LLMRequest) -> str:
        seen.append(request)
        return "done"

    fake = gateway(
        scripts={Purpose.GROUND: answer},
        faults=[Fault(FaultKind.BAD_TOOL_ARGS, count=1)],
        sink=sink,
    )

    response = await fake.complete(request_for(Purpose.GROUND))

    assert response.finish_reason == "stop"
    assert len(sink.calls) == 2
    assert (
        seen[1]
        .messages[-1]
        .content.startswith(
            "Your tool calls could not be used: tool call 1: the arguments are not JSON"
        )
    )


async def test_tool_arguments_still_bad_after_the_repair_are_an_error_result() -> None:
    fake = gateway(
        scripts={Purpose.GROUND: ["done"]}, faults=[Fault(FaultKind.BAD_TOOL_ARGS, count=2)]
    )

    response = await fake.complete(request_for(Purpose.GROUND))

    assert response.finish_reason == "tool_args_invalid"
    assert response.tool_calls == []


# Tool calls Groq refused: a 400 `tool_use_failed` is repaired like arguments that are not JSON.

PAYSLIPS_INVALID: Final = (
    "tool call validation failed: parameters for tool list_my_payslips did not match schema: "
    "errors: [`/fy`: '2026' does not match pattern '^[0-9]{4}-[0-9]{2}$']"
)
RAW_CALL: Final = '{"name": "list_my_payslips", "arguments": {"fy": "2026"}}'
PAYSLIPS: Final = ToolSpec(
    name="list_my_payslips",
    description="The asker's payslips for one financial year.",
    parameters={
        "type": "object",
        "properties": {"fy": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}$"}},
    },
)
PAYSLIPS_CALL: Final = ToolCall(id="call_1", name="list_my_payslips", args={"fy": "2026-27"})
REFUSED: Final = (
    400,
    {
        "error": {
            "message": PAYSLIPS_INVALID,
            "type": "invalid_request_error",
            "code": "tool_use_failed",
            "failed_generation": RAW_CALL,
        }
    },
)
CALLED: Final = (
    200,
    {
        "choices": [
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "list_my_payslips",
                                "arguments": '{"fy": "2026-27"}',
                            },
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 90, "completion_tokens": 12},
    },
)


def groq_gateway(
    answers: list[tuple[int, dict[str, Any]]], sent: list[dict[str, Any]], sink: MemoryUsageSink
) -> Gateway:
    """A live gateway on Groq, which gives each answer in turn through a mock transport."""

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        status, body = answers[min(len(sent), len(answers)) - 1]
        return httpx.Response(status, json=body)

    registry = load_registry()
    chat = GroqChat(
        base_url="https://groq.test/openai/v1",
        api_key=SecretStr("not-a-real-key"),
        transport=httpx.MockTransport(handler),
    )
    return Gateway(
        GatewayParts(
            mode=LlmMode.LIVE,
            registry=registry,
            prompts=PROMPTS,
            chat=chat,
            embedder=FakeEmbedder(),
            reranker=FakeReranker(),
            ticker=ManualTicker(),
            sink=sink,
            embed_model=registry.models[FAKE_EMBED_MODEL.id],
            rerank_model=registry.models[FAKE_RERANK_MODEL.id],
            fake_chat=False,
        )
    )


async def test_tool_calls_groq_refused_get_one_repair_call_with_its_message() -> None:
    sent: list[dict[str, Any]] = []
    sink = MemoryUsageSink()
    groq = groq_gateway([REFUSED, CALLED], sent, sink)

    response = await groq.complete(request_for(Purpose.GROUND, tools=[PAYSLIPS]))

    assert len(sent) == 2
    raw, problem = sent[1]["messages"][-2:]
    assert raw == {"role": "assistant", "content": RAW_CALL}
    assert problem == {
        "role": "user",
        "content": f"Your tool calls could not be used: {PAYSLIPS_INVALID}. "
        "Call the tools again, with arguments that match each tool's parameters.",
    }
    assert sent[1]["messages"][:-2] == sent[0]["messages"]
    assert (response.tool_calls, response.finish_reason) == ([PAYSLIPS_CALL], "tool_calls")
    assert [(row.status, row.tokens_out) for row in sink.calls] == [
        (CallStatus.OK, 0),
        (CallStatus.OK, 12),
    ]


async def test_tool_calls_groq_refuses_again_after_the_repair_are_an_error_result() -> None:
    sent: list[dict[str, Any]] = []
    groq = groq_gateway([REFUSED], sent, MemoryUsageSink())

    response = await groq.complete(request_for(Purpose.GROUND, tools=[PAYSLIPS]))

    assert len(sent) == 2
    assert (response.text, response.tool_calls) == (RAW_CALL, [])
    assert response.finish_reason == "tool_args_invalid"


async def test_scripted_tool_calls_still_bad_after_the_repair_are_an_error_result() -> None:
    seen: list[LLMRequest] = []

    def answer(request: LLMRequest) -> ScriptReply:
        seen.append(request)
        return ScriptReply(text=RAW_CALL, bad_tool_calls=(PAYSLIPS_INVALID,))

    fake = gateway(scripts={Purpose.GROUND: answer})

    response = await fake.complete(request_for(Purpose.GROUND, tools=[PAYSLIPS]))

    assert len(seen) == 2
    assert (
        seen[1]
        .messages[-1]
        .content.startswith(
            f"Your tool calls could not be used: {PAYSLIPS_INVALID}. Call the tools again"
        )
    )
    assert (response.finish_reason, response.tool_calls) == ("tool_args_invalid", [])


# Budgets.


async def test_a_run_budget_counts_calls_and_tokens_and_refuses_the_third_call() -> None:
    budget = RunBudget()
    fake = gateway(scripts={Purpose.GROUND: ["yes"]})
    request = request_for(Purpose.GROUND, run_budget=budget)

    await fake.complete(request)
    await fake.complete(request)
    with pytest.raises(BudgetExceeded) as refused:
        await fake.complete(request)

    assert (refused.value.scope, refused.value.retry_after) == (BudgetScope.RUN, None)
    assert budget.calls == 2
    assert budget.tokens > 0


async def test_a_run_budget_refuses_a_call_whose_estimate_passes_its_tokens() -> None:
    budget = RunBudget(max_tokens=500)

    with pytest.raises(BudgetExceeded):
        await gateway().complete(answer_request("Sick leave?", run_budget=budget))

    assert budget.calls == 0


async def test_a_person_s_and_everyone_s_daily_budgets_refuse_until_midnight() -> None:
    ticker = ManualTicker()
    person, other = uuid.uuid4(), uuid.uuid4()
    sink = MemoryUsageSink()
    # Each answer uses 1,304 tokens; each call is estimated at about 1,030 before it is made.
    fake = gateway(
        ticker=ticker,
        sink=sink,
        scripts={Purpose.GROUND: ["word " * 1000]},
        user_daily_tokens=2000,
        global_daily_tokens=2000,
    )

    await fake.complete(request_for(Purpose.GROUND, user_id=person))
    with pytest.raises(BudgetExceeded) as personal:
        await fake.complete(request_for(Purpose.GROUND, user_id=person))
    await fake.complete(
        request_for(Purpose.GROUND, user_id=other, budget_class=BudgetClass.INTERACTIVE)
    )
    with pytest.raises(BudgetExceeded) as everyone:
        await fake.complete(request_for(Purpose.GROUND, budget_class=BudgetClass.INTERACTIVE))

    assert personal.value.scope is BudgetScope.USER
    assert everyone.value.scope is BudgetScope.GLOBAL
    # The ticker starts at 04:30 UTC: 19.5 hours to midnight.
    assert personal.value.retry_after == pytest.approx(19.5 * 3600)
    assert [row.error_class for row in sink.calls] == [
        None,
        ErrorClass.BUDGET_EXCEEDED,
        None,
        ErrorClass.BUDGET_EXCEEDED,
    ]


# Vectors and scores.


async def test_embeddings_are_384_floats_of_length_one_under_the_fake_model() -> None:
    texts = ["Unused sick leave can be carried forward", "", "carry forward unused sick leave"]

    result = await gateway().embed(texts, kind=EmbedKind.DOCUMENT, call=CALL)

    assert result.model == gateway().embedding_model() == "fake/hash-384-v1"
    assert [len(vector) for vector in result.vectors] == [384] * 3
    assert all(math.isclose(math.hypot(*vector), 1.0, rel_tol=1e-6) for vector in result.vectors)
    assert result.vectors[1] == [1.0] + [0.0] * 383


async def test_rerank_scores_lie_between_zero_and_one_in_the_passages_order() -> None:
    result = await gateway().rerank(
        "Can I carry forward unused sick leave?",
        ["Unused sick leave can be carried forward.", "Salaries are paid monthly."],
        call=CALL,
    )

    assert result.model == "fake/lexical-v1"
    assert result.scores == [1.0, 0.0]


async def test_vector_calls_write_one_row_each_and_nothing_to_embed_writes_none() -> None:
    sink = MemoryUsageSink()
    fake = gateway(sink=sink)

    await fake.embed(["a", "b"], kind=EmbedKind.QUERY, call=CALL)
    await fake.rerank("q", ["a", "b", "c"], call=CALL)
    empty = await fake.embed([], kind=EmbedKind.QUERY, call=CALL)

    assert empty.vectors == []
    assert [(row.operation, row.items, row.model, row.neurons) for row in sink.calls] == [
        (CallOperation.EMBED, 2, "fake/hash-384-v1", None),
        (CallOperation.RERANK, 3, "fake/lexical-v1", None),
    ]


async def test_a_vector_fault_retries_then_gives_up_as_unavailable() -> None:
    sink = MemoryUsageSink()
    fake = gateway(ticker=ManualTicker(), sink=sink, faults=[Fault(FaultKind.SERVER_ERROR)])

    with pytest.raises(ProviderUnavailable, match="kept failing"):
        await fake.rerank("q", ["a"], call=CALL)

    (row,) = sink.calls
    assert (row.retries, row.error_class) == (2, ErrorClass.SERVER_ERROR)


async def test_with_the_reranker_off_rerank_is_refused_without_a_call() -> None:
    fake = gateway_from_settings(
        Settings(_env_file=None, reranker_enabled=False, llm_mode=LlmMode.FAKE),
        sessions=None,
        redis=None,
    )

    with pytest.raises(ProviderUnavailable, match="reranker disabled"):
        await fake.rerank("question", ["passage"], call=CALL)

    assert fake.reranker_model() is None
    assert fake.status().reranker_model is None


async def test_a_process_can_give_the_sink_every_calls_usage_goes_to() -> None:
    sink = MemoryUsageSink()
    fake = gateway_from_settings(
        Settings(_env_file=None, llm_mode=LlmMode.FAKE), sessions=None, redis=None, sink=sink
    )

    await fake.rerank("question", ["passage"], call=CALL)

    (row,) = sink.calls
    assert row.operation is CallOperation.RERANK


# The ledger.


async def test_every_call_writes_one_row_with_its_prompt_digest_and_usage() -> None:
    sink = MemoryUsageSink()
    run_id, user_id = uuid.uuid4(), uuid.uuid4()
    fake = gateway(sink=sink)

    response = await fake.complete(
        answer_request("Can I carry forward unused sick leave?", run_id=run_id, user_id=user_id)
    )

    (row,) = sink.calls
    template = PROMPTS.template("test.answer")
    assert (row.operation, row.purpose, row.tier, row.mode) == (
        CallOperation.CHAT,
        Purpose.ANSWER,
        Tier.STRONG,
        LlmMode.FAKE,
    )
    assert (row.prompt_id, row.prompt_version, row.prompt_sha256) == (
        "test.answer",
        1,
        template.sha256,
    )
    assert (row.tokens_in, row.tokens_out) == (
        response.usage.input_tokens,
        response.usage.output_tokens,
    )
    assert (row.run_id, row.user_id, row.cassette, row.status) == (
        run_id,
        user_id,
        CassetteUse.NONE,
        CallStatus.OK,
    )
    assert row.request_sha256 is not None
    assert len(row.request_sha256) == 64


async def test_the_call_log_carries_no_message_text(logs: LogCapture) -> None:
    secret_question = "What is the unmistakable zebra policy?"

    await gateway().complete(answer_request(secret_question))

    (line,) = logs.events("llm_call")
    assert line["model"] == "fake/extractive-v1"
    assert "zebra" not in logs.text


# Modes, from the settings.


@pytest.mark.usefixtures("test_prompts")
async def test_recording_with_the_fake_source_then_replaying_gives_the_same_answers(
    tmp_path: Path,
) -> None:
    request = answer_request("Can I carry forward unused sick leave?")
    recorder = gateway_from_settings(
        settings_for(tmp_path, LlmMode.RECORD), sessions=None, redis=None
    )
    recorded = await recorder.complete(request)
    vectors = await recorder.embed(["sick leave"], kind=EmbedKind.QUERY, call=CALL)
    scores = await recorder.rerank("sick leave", ["Sick leave is 12 days."], call=CALL)
    await recorder.aclose()

    player = gateway_from_settings(
        settings_for(tmp_path, LlmMode.REPLAY), sessions=None, redis=None
    )
    replayed = await player.complete(request)
    streamed = [item async for item in player.stream(request)]
    again = await player.embed(["sick leave"], kind=EmbedKind.QUERY, call=CALL)
    rescored = await player.rerank("sick leave", ["Sick leave is 12 days."], call=CALL)

    assert (recorded.cassette, recorded.source) == ("recorded", RecordSource.FAKE)
    assert (replayed.cassette, replayed.source, replayed.text) == (
        "hit",
        RecordSource.FAKE,
        recorded.text,
    )
    assert isinstance(streamed[-1], StreamEnd)
    assert streamed[-1].response.text == recorded.text
    assert again.vectors == vectors.vectors
    assert vectors.model == again.model == "@cf/baai/bge-small-en-v1.5:cls"
    assert rescored.scores == scores.scores


@pytest.mark.usefixtures("test_prompts")
async def test_a_call_repaired_while_recording_is_repaired_again_on_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = [
        ScriptReply(text=RAW_CALL, bad_tool_calls=(PAYSLIPS_INVALID,)),
        ScriptReply(tool_calls=(PAYSLIPS_CALL,)),
    ]
    monkeypatch.setattr(gateway_module, "FakeChat", lambda: FakeChat({Purpose.GROUND: answers}))
    request = request_for(Purpose.GROUND, tools=[PAYSLIPS])
    recorder = gateway_from_settings(
        settings_for(tmp_path, LlmMode.RECORD), sessions=None, redis=None
    )
    recorded = await recorder.complete(request)
    await recorder.aclose()
    sink = MemoryUsageSink()
    monkeypatch.setattr(gateway_module, "MemoryUsageSink", lambda: sink)
    player = gateway_from_settings(
        settings_for(tmp_path, LlmMode.REPLAY), sessions=None, redis=None
    )

    replayed = await player.complete(request)

    kept = sorted(
        read_chat_file(path).recording.bad_tool_calls for path in chat_files(tmp_path / "unit")
    )
    assert kept == [(), (PAYSLIPS_INVALID,)]
    assert replayed.tool_calls == recorded.tool_calls == [PAYSLIPS_CALL]
    assert (replayed.text, replayed.finish_reason, replayed.usage, replayed.cassette) == (
        recorded.text,
        recorded.finish_reason,
        recorded.usage,
        "hit",
    )
    assert [row.cassette for row in sink.calls] == [CassetteUse.HIT, CassetteUse.HIT]


@pytest.mark.usefixtures("test_prompts")
async def test_a_replayed_embedding_or_score_is_logged_with_who_answered_its_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = gateway_from_settings(
        settings_for(tmp_path, LlmMode.RECORD), sessions=None, redis=None
    )
    await recorder.embed(["sick leave"], kind=EmbedKind.QUERY, call=CALL)
    await recorder.rerank("sick leave", ["Sick leave is 12 days."], call=CALL)
    await recorder.aclose()
    sink = MemoryUsageSink()
    monkeypatch.setattr(gateway_module, "MemoryUsageSink", lambda: sink)
    player = gateway_from_settings(
        settings_for(tmp_path, LlmMode.REPLAY), sessions=None, redis=None
    )

    embedded = await player.embed(["sick leave"], kind=EmbedKind.QUERY, call=CALL)
    scored = await player.rerank("sick leave", ["Sick leave is 12 days."], call=CALL)

    assert (embedded.replayed_from, scored.replayed_from) == (
        {RecordSource.FAKE},
        {RecordSource.FAKE},
    )
    assert [(row.operation, row.cassette, row.source) for row in sink.calls] == [
        (CallOperation.EMBED, CassetteUse.HIT, RecordSource.FAKE),
        (CallOperation.RERANK, CassetteUse.HIT, RecordSource.FAKE),
    ]


@pytest.mark.usefixtures("test_prompts")
async def test_a_strict_replay_miss_raises_and_is_written_as_a_miss(tmp_path: Path) -> None:
    player = gateway_from_settings(
        settings_for(tmp_path, LlmMode.REPLAY), sessions=None, redis=None
    )

    with pytest.raises(CassetteMiss) as missed:
        await player.complete(answer_request("Never recorded?"))
    with pytest.raises(CassetteMiss):
        await player.embed(["never recorded"], kind=EmbedKind.DOCUMENT, call=CALL)

    assert missed.value.operation == "chat"


@pytest.mark.usefixtures("test_prompts")
async def test_a_strict_replay_of_a_call_no_model_could_take_is_unavailable_as_when_recorded(
    tmp_path: Path,
) -> None:
    # The guard tier's model is disabled: a live run got "unavailable" and recorded nothing.
    player = gateway_from_settings(
        settings_for(tmp_path, LlmMode.REPLAY), sessions=None, redis=None
    )

    with pytest.raises(ProviderUnavailable) as unavailable:
        await player.complete(request_for(Purpose.GUARD, tier=Tier.GUARD))
    with pytest.raises(CassetteMiss):
        await player.complete(request_for(Purpose.GUARD, tier=Tier.FAST))

    assert not isinstance(unavailable.value, CassetteMiss)
    assert unavailable.value.reason == gateway_module.NO_MODEL


@pytest.mark.usefixtures("test_prompts")
async def test_a_recorded_call_whose_tier_is_disabled_still_replays(tmp_path: Path) -> None:
    # Recorded on the fake, which answers every tier; replayed where the tier has no model.
    request = answer_request("Is sick leave paid?").model_copy(update={"tier": Tier.GUARD})
    recorder = gateway_from_settings(
        settings_for(tmp_path, LlmMode.RECORD), sessions=None, redis=None
    )
    recorded = await recorder.complete(request)
    await recorder.aclose()

    player = gateway_from_settings(
        settings_for(tmp_path, LlmMode.REPLAY), sessions=None, redis=None
    )
    replayed = await player.complete(request)

    assert (replayed.cassette, replayed.source, replayed.text) == (
        "hit",
        RecordSource.FAKE,
        recorded.text,
    )


@pytest.mark.usefixtures("test_prompts")
async def test_replay_or_record_replays_what_it_has_and_records_the_rest(tmp_path: Path) -> None:
    settings = settings_for(tmp_path, LlmMode.REPLAY_OR_RECORD)
    first = gateway_from_settings(settings, sessions=None, redis=None)
    await first.complete(answer_request("Sick leave?"))
    second = gateway_from_settings(settings, sessions=None, redis=None)

    hit = await second.complete(answer_request("Sick leave?"))
    miss = await second.complete(answer_request("Pay day?"))

    assert (hit.cassette, miss.cassette) == ("hit", "recorded")


@pytest.mark.usefixtures("test_prompts")
async def test_recording_from_the_live_source_passes_over_what_the_fake_source_recorded(
    tmp_path: Path,
) -> None:
    request = answer_request("Can I carry forward unused sick leave?")
    recorder = gateway_from_settings(
        settings_for(tmp_path, LlmMode.RECORD), sessions=None, redis=None
    )
    await recorder.complete(request)
    await recorder.embed(["sick leave"], kind=EmbedKind.QUERY, call=CALL)
    await recorder.aclose()
    live = settings_for(tmp_path, LlmMode.REPLAY_OR_RECORD).model_copy(
        update={"llm_record_source": RecordSource.LIVE}
    )
    rerecorder = gateway_from_settings(live, sessions=None, redis=None)

    # The fake recordings count as missing, so the calls go to the live providers, which the test
    # profile never reaches.
    with pytest.raises(ProviderUnavailable, match="network calls are off in the test profile"):
        await rerecorder.complete(request)
    with pytest.raises(ProviderUnavailable, match="network calls are off in the test profile"):
        await rerecorder.embed(["sick leave"], kind=EmbedKind.QUERY, call=CALL)


@pytest.mark.usefixtures("test_prompts")
@pytest.mark.parametrize(
    ("mode", "source"),
    [
        (LlmMode.LIVE, RecordSource.LIVE),
        (LlmMode.RECORD, RecordSource.LIVE),
        (LlmMode.REPLAY_OR_RECORD, RecordSource.LIVE),
    ],
)
async def test_the_test_profile_never_reaches_a_provider(
    tmp_path: Path, mode: LlmMode, source: RecordSource
) -> None:
    settings = settings_for(tmp_path, mode).model_copy(update={"llm_record_source": source})
    offline = gateway_from_settings(settings, sessions=None, redis=None)

    with pytest.raises(ProviderUnavailable, match="network calls are off in the test profile"):
        await offline.complete(answer_request("Sick leave?"))
    with pytest.raises(ProviderUnavailable, match="network calls are off in the test profile"):
        await offline.embed(["sick leave"], kind=EmbedKind.QUERY, call=CALL)
    with pytest.raises(ProviderUnavailable, match="network calls are off in the test profile"):
        async for _ in offline.stream(answer_request("Sick leave?")):
            pass

    assert offline.status().mode is mode
    await offline.aclose()


@pytest.mark.usefixtures("test_prompts")
async def test_live_without_keys_is_not_configured_and_refuses_at_once() -> None:
    ticker = ManualTicker()
    settings = Settings(
        _env_file=None,
        app_profile=AppProfile.DEV,
        llm_mode=LlmMode.LIVE,
        groq_api_key=None,
        cloudflare_account_id=None,
        cloudflare_api_token=None,
    )
    live = gateway_from_settings(settings, sessions=None, redis=None, ticker=ticker)

    with pytest.raises(ProviderUnavailable, match="not configured"):
        await live.complete(answer_request("Sick leave?"))
    with pytest.raises(ProviderUnavailable, match="not configured"):
        await live.rerank("q", ["a"], call=CALL)

    assert ticker.monotonic() == 0.0
    status = live.status()
    assert [model.model for model in status.models] == [
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "qwen/qwen3.8-27b",
        "@cf/baai/bge-small-en-v1.5",
        "@cf/baai/bge-reranker-base",
    ]
    assert status.daily_neurons == 10_000
    assert status.models[0].requests_left == 10
    await live.aclose()


async def test_the_fake_gateway_s_status_names_its_models_and_their_tiers() -> None:
    status = gateway().status()

    assert (status.mode, status.record_source, status.daily_neurons) == (
        LlmMode.FAKE,
        RecordSource.LIVE,
        None,
    )
    assert [(model.model, model.requests_left) for model in status.models] == [
        ("fake/extractive-v1", None),
        ("fake/hash-384-v1", None),
        ("fake/lexical-v1", None),
    ]
    assert status.models[0].tiers[:2] == [Tier.FAST, Tier.STRONG]


# Requests and errors.


def test_a_request_names_exactly_one_of_tier_and_model() -> None:
    prompt_ref = PromptRef(id="probe", version=1)
    with pytest.raises(ValidationError, match="exactly one of tier and model"):
        LLMRequest(purpose=Purpose.ANSWER, prompt=prompt_ref, budget_class=BudgetClass.INTERACTIVE)
    with pytest.raises(ValidationError, match="exactly one of tier and model"):
        LLMRequest(
            purpose=Purpose.ANSWER,
            tier=Tier.STRONG,
            model="openai/gpt-oss-120b",
            prompt=prompt_ref,
            budget_class=BudgetClass.INTERACTIVE,
        )

    pinned = LLMRequest(
        purpose=Purpose.ANSWER,
        model="openai/gpt-oss-120b",
        prompt=prompt_ref,
        budget_class=BudgetClass.INTERACTIVE,
    )

    assert pinned.tier is None


def test_a_request_is_frozen_refuses_unknown_fields_and_shares_its_run_budget() -> None:
    budget = RunBudget()
    request = answer_request("Question?", run_budget=budget, run_id=uuid.uuid4())

    with pytest.raises(ValidationError):
        answer_request("Question?", stream=True)
    with pytest.raises(ValidationError):
        request.temperature = 1.0  # type: ignore[misc]
    copy = request.model_copy(
        update={"messages": [Message(role=MessageRole.USER, content="again")]}
    )

    assert copy.run_budget is budget
    assert (budget.max_calls, budget.max_tokens, budget.calls, budget.tokens) == (2, 6000, 0, 0)


def test_the_errors_callers_degrade_on_and_those_that_propagate() -> None:
    degrade = (
        QuotaExhausted(30.0),
        BudgetExceeded(BudgetScope.USER, retry_after=3600.0),
        ProviderUnavailable("groq", "not configured"),
        DeadlineExceeded("groq"),
        ModelOutputError("empty answer"),
        StructuredOutputError("no match"),
    )
    propagate = (
        CassetteMiss("chat", "ab" * 32, "no recording of this prompt"),
        FakeScriptMissing("route"),
    )

    assert all(isinstance(error, GatewayError) for error in (*degrade, *propagate))
    assert isinstance(DeadlineExceeded("groq"), ProviderUnavailable)
    assert isinstance(StructuredOutputError("x"), ModelOutputError)
    assert str(QuotaExhausted(29.2)).endswith("try again in 30 seconds.")
    assert BudgetExceeded(BudgetScope.RUN).retry_after is None
    assert str(ProviderUnavailable("groq", "not configured")) == (
        "The groq provider is unavailable: not configured."
    )
