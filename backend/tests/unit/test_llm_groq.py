"""Groq's chat provider, against `httpx.MockTransport` only: bodies, headers, streams, failures."""

import json
from collections.abc import Callable, Iterator
from typing import Any, Final

import httpx
import pytest
from pydantic import SecretStr

from verve.ai.llm.providers.base import (
    FailureKind,
    ProviderCall,
    ProviderDelta,
    ProviderFailure,
    ProviderReply,
    RateLimitHeaders,
)
from verve.ai.llm.providers.groq import TOOL_ERROR_MAX, GroqChat, request_body
from verve.ai.llm.registry import load_registry
from verve.ai.llm.structured import strict_schema
from verve.ai.llm.types import (
    BudgetClass,
    LLMRequest,
    Message,
    MessageRole,
    PromptRef,
    Purpose,
    Tier,
    ToolSpec,
)

REGISTRY: Final = load_registry()
GPT: Final = REGISTRY.models["openai/gpt-oss-120b"]
QWEN: Final = REGISTRY.models["qwen/qwen3.8-27b"]
KEY: Final = SecretStr("not-a-real-key")
BASE_URL: Final = "https://groq.test/openai/v1"
HEADERS: Final = {
    "x-ratelimit-limit-requests": "1000",
    "x-ratelimit-remaining-requests": "997",
    "x-ratelimit-reset-requests": "2m59.56s",
    "x-ratelimit-limit-tokens": "8000",
    "x-ratelimit-remaining-tokens": "7400",
    "x-ratelimit-reset-tokens": "7.66s",
}
SEARCH: Final = ToolSpec(
    name="search", description="Search the policies.", parameters={"type": "object"}
)

type Handler = Callable[[httpx.Request], httpx.Response]


def call(model: Any = GPT, **request: Any) -> ProviderCall:
    fields: dict[str, Any] = {"tier": Tier.STRONG, **request}
    llm_request = LLMRequest(
        purpose=Purpose.ANSWER,
        prompt=PromptRef(id="test.answer", version=1),
        budget_class=BudgetClass.INTERACTIVE,
        **fields,
    )
    messages = (
        Message(role=MessageRole.SYSTEM, content="Answer from the sources."),
        Message(role=MessageRole.USER, content="How many days of sick leave?"),
    )
    return ProviderCall(request=llm_request, model=model, messages=messages, timeout=12.0)


def completion(content: str | None = "Twelve days [1].", **message: Any) -> dict[str, Any]:
    return {
        "choices": [{"message": {"content": content, **message}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 40, "completion_tokens": 6},
    }


def groq(handler: Handler) -> GroqChat:
    return GroqChat(base_url=BASE_URL, api_key=KEY, transport=httpx.MockTransport(handler))


def sse(*chunks: dict[str, Any] | str) -> bytes:
    lines = [f"data: {chunk if isinstance(chunk, str) else json.dumps(chunk)}" for chunk in chunks]
    return ("\n\n".join(lines) + "\n\n").encode()


# Requests.


def test_a_body_names_the_model_messages_and_limits_and_asks_for_no_reasoning() -> None:
    body = request_body(call(temperature=0.2, max_output_tokens=300), stream=False)

    assert body == {
        "model": "openai/gpt-oss-120b",
        "messages": [
            {"role": "system", "content": "Answer from the sources."},
            {"role": "user", "content": "How many days of sick leave?"},
        ],
        "temperature": 0.2,
        "max_completion_tokens": 300,
        "stream": False,
        "reasoning_effort": "low",
        "include_reasoning": False,
    }


def test_a_stream_body_asks_for_usage_and_tools_are_offered() -> None:
    body = request_body(call(QWEN, tools=[SEARCH]), stream=True)

    assert body["stream_options"] == {"include_usage": True}
    assert body["tool_choice"] == "auto"
    assert body["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "search",
                "description": "Search the policies.",
                "parameters": {"type": "object"},
            },
        }
    ]
    assert "reasoning_effort" not in body


def test_a_structured_call_gets_the_format_its_model_supports() -> None:
    schema = strict_schema(ToolSpec)
    strict = request_body(
        ProviderCall(
            request=call().request, model=GPT, messages=call().messages, response_schema=schema
        ),
        stream=False,
    )
    loose = request_body(
        ProviderCall(
            request=call().request, model=QWEN, messages=call().messages, response_schema=schema
        ),
        stream=False,
    )

    assert strict["response_format"]["type"] == "json_schema"
    assert strict["response_format"]["json_schema"]["strict"] is True
    assert len(strict["messages"]) == 2
    assert loose["response_format"] == {"type": "json_object"}
    assert loose["messages"][0]["role"] == "system"
    assert loose["messages"][0]["content"].startswith("Answer with one JSON object")


async def test_a_call_posts_to_completions_with_the_key_as_a_bearer_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=completion(), headers=HEADERS)

    provider = groq(handler)

    reply = await provider.chat(call())
    await provider.aclose()

    (request,) = seen
    assert str(request.url) == f"{BASE_URL}/chat/completions"
    assert request.headers["authorization"] == "Bearer not-a-real-key"
    assert json.loads(request.content)["model"] == "openai/gpt-oss-120b"
    assert (reply.text, reply.finish_reason, reply.model) == (
        "Twelve days [1].",
        "stop",
        "openai/gpt-oss-120b",
    )
    assert (reply.usage.input_tokens, reply.usage.output_tokens) == (40, 6)
    assert reply.headers == RateLimitHeaders(
        limit_requests=1000,
        remaining_requests=997,
        reset_requests=pytest.approx(179.56),  # type: ignore[arg-type]
        limit_tokens=8000,
        remaining_tokens=7400,
        reset_tokens=pytest.approx(7.66),  # type: ignore[arg-type]
    )


# Failures.


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (429, FailureKind.RATE_LIMITED),
        (500, FailureKind.SERVER_ERROR),
        (503, FailureKind.SERVER_ERROR),
        (400, FailureKind.INVALID_REQUEST),
        (413, FailureKind.INVALID_REQUEST),
        (422, FailureKind.INVALID_REQUEST),
        (401, FailureKind.REFUSED),
        (403, FailureKind.REFUSED),
        (404, FailureKind.NOT_FOUND),
    ],
)
async def test_a_status_other_than_2xx_is_a_failure_of_its_kind(
    status: int, kind: FailureKind
) -> None:
    provider = groq(lambda _: httpx.Response(status, json={"error": {"message": "no"}}))

    with pytest.raises(ProviderFailure) as failed:
        await provider.chat(call())

    assert (failed.value.kind, failed.value.status) == (kind, status)


async def test_a_429_carries_its_retry_after_and_headers() -> None:
    headers = {**HEADERS, "retry-after": "12", "x-ratelimit-remaining-tokens": "0"}
    provider = groq(lambda _: httpx.Response(429, json={}, headers=headers))

    with pytest.raises(ProviderFailure) as failed:
        await provider.chat(call())

    assert failed.value.retry_after == 12
    assert failed.value.headers is not None
    assert failed.value.headers.remaining_tokens == 0


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        json.dumps({"choices": []}).encode(),
        json.dumps(completion(content="   ")).encode(),
        json.dumps(completion(content=None)).encode(),
    ],
)
async def test_a_200_without_a_usable_answer_is_empty(body: bytes) -> None:
    provider = groq(lambda _: httpx.Response(200, content=body))

    with pytest.raises(ProviderFailure) as failed:
        await provider.chat(call())

    assert failed.value.kind is FailureKind.EMPTY


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (httpx.ReadTimeout("slow"), FailureKind.TIMEOUT),
        (httpx.ConnectError("down"), FailureKind.CONNECTION),
    ],
)
async def test_timeouts_and_connection_errors_are_failures(
    error: Exception, kind: FailureKind
) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise error

    with pytest.raises(ProviderFailure) as failed:
        await groq(handler).chat(call())

    assert failed.value.kind is kind


# Tool calls.


async def test_tool_calls_come_back_with_their_arguments_and_bad_ones_apart() -> None:
    tool_calls = [
        {"id": "call-a", "function": {"name": "search", "arguments": '{"query": "sick"}'}},
        {"id": "call-b", "function": {"name": "search", "arguments": '{"query": '}},
        {"id": "call-c", "function": {"name": "lookup", "arguments": "[1]"}},
        {"id": "call-d", "function": {"arguments": "{}"}},
    ]
    provider = groq(lambda _: httpx.Response(200, json=completion("", tool_calls=tool_calls)))

    reply = await provider.chat(call(tools=[SEARCH]))

    assert [(tool.id, tool.name, tool.args) for tool in reply.tool_calls] == [
        ("call-a", "search", {"query": "sick"})
    ]
    assert reply.bad_tool_calls == (
        "search: the arguments are not JSON",
        "lookup: the arguments are not a JSON object",
        "tool call 4: no function name",
    )


# Tool calls Groq refused: a 400 `tool_use_failed`.

PAYSLIPS_INVALID: Final = (
    "tool call validation failed: parameters for tool list_my_payslips did not match schema: "
    "errors: [`/fy`: '2026' does not match pattern '^[0-9]{4}-[0-9]{2}$']"
)


def tool_use_failed(**error: Any) -> dict[str, Any]:
    return {
        "error": {
            "message": PAYSLIPS_INVALID,
            "type": "invalid_request_error",
            "code": "tool_use_failed",
            **error,
        }
    }


async def test_a_refused_tool_call_is_a_reply_with_groq_s_message_and_the_raw_output() -> None:
    generation = '{"name": "list_my_payslips", "arguments": {"fy": "2026"}}'
    provider = groq(
        lambda _: httpx.Response(
            400, json=tool_use_failed(failed_generation=generation), headers=HEADERS
        )
    )

    reply = await provider.chat(call(tools=[SEARCH]))

    assert reply.bad_tool_calls == (PAYSLIPS_INVALID,)
    assert (reply.text, reply.tool_calls, reply.finish_reason) == (generation, (), "tool_calls")
    assert (reply.usage.input_tokens, reply.usage.output_tokens) == (0, 0)
    assert reply.model == "openai/gpt-oss-120b"
    assert reply.headers is not None
    assert reply.headers.remaining_tokens == 7400


@pytest.mark.parametrize(
    "error",
    [{}, {"failed_generation": None}, {"failed_generation": ["not", "text"]}],
    ids=["no raw output", "a null raw output", "a raw output that is not text"],
)
async def test_a_refused_tool_call_without_raw_output_text_has_no_text(
    error: dict[str, Any],
) -> None:
    provider = groq(lambda _: httpx.Response(400, json=tool_use_failed(**error)))

    reply = await provider.chat(call(tools=[SEARCH]))

    assert (reply.text, reply.bad_tool_calls) == ("", (PAYSLIPS_INVALID,))
    assert reply.headers is None


async def test_a_refused_tool_call_keeps_the_usage_its_body_reports() -> None:
    body = {**tool_use_failed(), "usage": {"prompt_tokens": 310, "completion_tokens": 24}}
    provider = groq(lambda _: httpx.Response(400, json=body))

    reply = await provider.chat(call(tools=[SEARCH]))

    assert (reply.usage.input_tokens, reply.usage.output_tokens) == (310, 24)


async def test_groq_s_message_is_cut_short_and_a_missing_one_is_named() -> None:
    long = groq(lambda _: httpx.Response(400, json=tool_use_failed(message="x" * 5000)))
    silent = groq(lambda _: httpx.Response(400, json=tool_use_failed(message=None)))

    cut = await long.chat(call(tools=[SEARCH]))
    named = await silent.chat(call(tools=[SEARCH]))

    assert cut.bad_tool_calls == ("x" * TOOL_ERROR_MAX,)
    assert named.bad_tool_calls == ("tool call validation failed",)


async def test_the_bad_tool_call_never_carries_the_request_or_the_key() -> None:
    provider = groq(lambda _: httpx.Response(400, json=tool_use_failed()))

    reply = await provider.chat(call(tools=[SEARCH]))

    (detail,) = reply.bad_tool_calls
    assert "not-a-real-key" not in detail
    assert "How many days of sick leave?" not in detail


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (400, json.dumps({"error": {"message": "no", "code": "invalid_request"}}).encode()),
        (400, json.dumps({"error": {"message": "no"}}).encode()),
        (400, json.dumps({"error": "tool_use_failed"}).encode()),
        (400, json.dumps(["tool_use_failed"]).encode()),
        (400, b"tool_use_failed"),
        (400, b"\xff\xfe"),
        (400, b""),
        (422, json.dumps(tool_use_failed()).encode()),
    ],
    ids=[
        "another code",
        "no code",
        "an error that is not an object",
        "a body that is not an object",
        "a body that is not JSON",
        "a body that is not UTF-8",
        "no body",
        "another status",
    ],
)
async def test_any_other_refusal_is_still_an_invalid_request(status: int, body: bytes) -> None:
    provider = groq(lambda _: httpx.Response(status, content=body))

    with pytest.raises(ProviderFailure) as failed:
        await provider.chat(call(tools=[SEARCH]))

    assert (failed.value.kind, failed.value.status) == (FailureKind.INVALID_REQUEST, status)


async def test_a_stream_refused_for_its_tool_calls_is_still_an_invalid_request() -> None:
    provider = groq(lambda _: httpx.Response(400, json=tool_use_failed()))

    with pytest.raises(ProviderFailure) as failed:
        _ = [item async for item in provider.stream(call(tools=[SEARCH]))]

    assert failed.value.kind is FailureKind.INVALID_REQUEST


# Streams.


def stream_handler(body: bytes, headers: dict[str, str] | None = None) -> Handler:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=body,
            headers={"content-type": "text/event-stream", **(headers or {})},
        )

    return handler


async def test_a_stream_yields_its_pieces_then_the_whole_reply_with_its_usage() -> None:
    body = sse(
        {"choices": [{"delta": {"role": "assistant", "content": "Twelve "}}]},
        {"choices": [{"delta": {"content": "days"}}]},
        {"choices": [{"delta": {"content": " [1]."}, "finish_reason": "stop"}]},
        {"choices": [], "x_groq": {"usage": {"prompt_tokens": 40, "completion_tokens": 3}}},
        "[DONE]",
    )
    provider = groq(stream_handler(body, HEADERS))

    items = [item async for item in provider.stream(call())]

    *pieces, reply = items
    assert [piece.text for piece in pieces if isinstance(piece, ProviderDelta)] == [
        "Twelve ",
        "days",
        " [1].",
    ]
    assert isinstance(reply, ProviderReply)
    assert (reply.text, reply.finish_reason) == ("Twelve days [1].", "stop")
    assert (reply.usage.input_tokens, reply.usage.output_tokens) == (40, 3)
    assert reply.headers is not None
    assert reply.headers.limit_tokens == 8000


async def test_streamed_tool_calls_are_gathered_by_index() -> None:
    body = sse(
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [{"index": 0, "id": "call-a", "function": {"name": "search"}}]
                    }
                }
            ]
        },
        {
            "choices": [
                {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '{"query":'}}]}}
            ]
        },
        {
            "choices": [
                {"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ' "x"}'}}]}}
            ],
            "usage": {"prompt_tokens": 9, "completion_tokens": 4},
        },
        "[DONE]",
    )
    provider = groq(stream_handler(body))

    items = [item async for item in provider.stream(call(tools=[SEARCH]))]

    (reply,) = items
    assert isinstance(reply, ProviderReply)
    assert [(tool.id, tool.name, tool.args) for tool in reply.tool_calls] == [
        ("call-a", "search", {"query": "x"})
    ]


async def test_a_stream_that_fails_raises_before_or_during_it() -> None:
    refused = groq(lambda _: httpx.Response(429, json={}, headers={"retry-after": "3"}))
    broken = groq(stream_handler(sse({"error": {"message": "overloaded"}})))
    empty = groq(stream_handler(sse("[DONE]")))

    with pytest.raises(ProviderFailure) as before:
        _ = [item async for item in refused.stream(call())]
    with pytest.raises(ProviderFailure) as during:
        _ = [item async for item in broken.stream(call())]
    with pytest.raises(ProviderFailure) as nothing:
        _ = [item async for item in empty.stream(call())]

    assert (before.value.kind, before.value.retry_after) == (FailureKind.RATE_LIMITED, 3)
    assert during.value.kind is FailureKind.SERVER_ERROR
    assert nothing.value.kind is FailureKind.EMPTY


class ClosingStream(httpx.AsyncByteStream):
    """A response body that notes whether it was closed."""

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.closed = False

    async def __aiter__(self) -> Iterator[bytes]:  # type: ignore[override]
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


async def test_closing_a_stream_early_closes_its_response() -> None:
    chunks = [sse({"choices": [{"delta": {"content": f"piece {n} "}}]}) for n in range(5)]
    body = ClosingStream(chunks)
    provider = groq(
        lambda _: httpx.Response(200, stream=body, headers={"content-type": "text/event-stream"})
    )

    stream = provider.stream(call())
    first = await anext(stream)
    await stream.aclose()  # type: ignore[attr-defined]

    assert first == ProviderDelta(text="piece 0 ")
    assert body.closed
