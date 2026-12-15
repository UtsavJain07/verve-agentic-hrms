"""Groq's chat models, through its OpenAI-compatible API, with `httpx`.

One attempt per call: `POST {base_url}/chat/completions` with the model, the messages, the
temperature, `max_completion_tokens`, the tools, the response format and, for a reasoning model,
its effort with the reasoning text left out of the answer. A stream reads server-sent `data:`
lines until `[DONE]`, its usage from the last chunk. The rate-limit headers of every answer go
back to the gateway, which corrects its quotas from them; a failed attempt raises
`ProviderFailure`, and the gateway decides what follows.

Groq checks the model's tool calls against the tools' schemas itself: when one does not match
(or names a tool the call did not offer), it answers 400 with the code `tool_use_failed`. That
is the model's mistake, not the request's, so a whole answer (`chat`) turns it into a reply with
no usable tool call and Groq's message as its one bad tool call, which the gateway repairs like
arguments that are not JSON. Every other 400 is an invalid request.

The key is sent as a bearer token and never logged; nothing here logs a prompt or an answer.
"""

import json
from collections.abc import AsyncIterator, Mapping
from http import HTTPStatus
from typing import Any, Final

import httpx
from pydantic import SecretStr

from verve.ai.llm.providers.base import (
    FailureKind,
    ProviderCall,
    ProviderDelta,
    ProviderFailure,
    ProviderReply,
    RateLimitHeaders,
    failure_for_status,
    rate_limit_headers,
)
from verve.ai.llm.structured import (
    needs_schema_instruction,
    response_format,
    schema_instruction,
)
from verve.ai.llm.types import Message, ToolCall, Usage

CONNECT_TIMEOUT_SECONDS: Final = 5.0
COMPLETIONS_PATH: Final = "chat/completions"
SSE_DATA: Final = "data:"
SSE_DONE: Final = "[DONE]"
SCHEMA_NAME: Final = "answer"
# The error code of a 400 whose only fault is the model's tool calls, and what its bad tool
# call says when Groq sends no message.
TOOL_USE_FAILED: Final = "tool_use_failed"
TOOL_USE_FAILED_DETAIL: Final = "tool call validation failed"
TOOL_CALLS_FINISH: Final = "tool_calls"
# The characters of Groq's validation message a bad tool call keeps, at most.
TOOL_ERROR_MAX: Final = 500


class GroqChat:
    """Chat on Groq.

    Args:
        base_url: The API's base URL, such as `https://api.groq.com/openai/v1`.
        api_key: The key, sent as a bearer token.
        transport: The HTTP transport; tests pass an `httpx.MockTransport`.
    """

    name: str = "groq"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: SecretStr,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key.get_secret_value()}"},
            transport=transport,
            timeout=httpx.Timeout(None, connect=CONNECT_TIMEOUT_SECONDS),
        )

    async def chat(self, call: ProviderCall) -> ProviderReply:
        """Return the whole answer to one call.

        A 400 `tool_use_failed` comes back as a reply whose one bad tool call is Groq's
        validation message, for the gateway to repair.

        Raises:
            ProviderFailure: If the attempt failed: a status other than 2xx (but that 400), a
                timeout, a connection error, or a 200 without a usable answer.
        """
        timeout = httpx.Timeout(call.timeout, connect=CONNECT_TIMEOUT_SECONDS)
        try:
            response = await self._client.post(
                COMPLETIONS_PATH, json=request_body(call, stream=False), timeout=timeout
            )
        except httpx.TimeoutException as exc:
            raise ProviderFailure(FailureKind.TIMEOUT) from exc
        except httpx.TransportError as exc:
            raise ProviderFailure(FailureKind.CONNECTION) from exc
        headers = rate_limit_headers(response.headers)
        if not response.is_success:
            rejected = _rejected_tool_calls(call, response, headers)
            if rejected is not None:
                return rejected
            raise failure_for_status(response.status_code, headers=headers)
        return _reply(call, _json(response.content, headers), headers)

    async def stream(self, call: ProviderCall) -> AsyncIterator[ProviderDelta | ProviderReply]:
        """Yield the answer piece by piece, then the whole reply once.

        Closing the generator closes the HTTP stream. A 400 `tool_use_failed` stays a failure
        here, unlike in `chat`: no call that offers tools streams, so there is nothing to repair.

        Raises:
            ProviderFailure: If the attempt failed, before or during the stream.
        """
        timeout = httpx.Timeout(call.timeout, connect=CONNECT_TIMEOUT_SECONDS)
        body = request_body(call, stream=True)
        try:
            async with self._client.stream(
                "POST", COMPLETIONS_PATH, json=body, timeout=timeout
            ) as response:
                headers = rate_limit_headers(response.headers)
                if not response.is_success:
                    await response.aread()
                    raise failure_for_status(response.status_code, headers=headers)
                async for item in _stream_items(call, response, headers):
                    yield item
        except httpx.TimeoutException as exc:
            raise ProviderFailure(FailureKind.TIMEOUT) from exc
        except httpx.TransportError as exc:
            raise ProviderFailure(FailureKind.CONNECTION) from exc

    async def aclose(self) -> None:
        """Close the HTTP client's connections."""
        await self._client.aclose()


def request_body(call: ProviderCall, *, stream: bool) -> dict[str, Any]:
    """Return the JSON body of one attempt."""
    model = call.model
    messages = list(call.messages)
    if call.response_schema is not None and needs_schema_instruction(model):
        messages = [schema_instruction(call.response_schema), *messages]
    body: dict[str, Any] = {
        "model": model.id,
        "messages": [message_body(message) for message in messages],
        "temperature": call.request.temperature,
        "max_completion_tokens": call.request.max_output_tokens,
        "stream": stream,
    }
    if stream:
        body["stream_options"] = {"include_usage": True}
    if call.request.tools:
        body["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in call.request.tools
        ]
        body["tool_choice"] = "auto"
    if call.response_schema is not None:
        response = response_format(model, SCHEMA_NAME, call.response_schema)
        if response is not None:
            body["response_format"] = response
    if model.reasoning_effort is not None:
        # The reasoning text is never asked for: only the answer is kept.
        body["reasoning_effort"] = model.reasoning_effort
        body["include_reasoning"] = False
    return body


def message_body(message: Message) -> dict[str, Any]:
    """Return one message as the API takes it.

    An assistant's message carries the tool calls it asked for, and a tool's message the id of the
    call it answers, so the model can tell which result belongs to which call.
    """
    body: dict[str, Any] = {"role": message.role.value, "content": message.content}
    if message.tool_calls:
        body["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.args)},
            }
            for call in message.tool_calls
        ]
    if message.tool_call_id is not None:
        body["tool_call_id"] = message.tool_call_id
    return body


async def _stream_items(
    call: ProviderCall, response: httpx.Response, headers: RateLimitHeaders | None
) -> AsyncIterator[ProviderDelta | ProviderReply]:
    pieces: list[str] = []
    tools: dict[int, dict[str, str]] = {}
    finish_reason = ""
    usage: Mapping[str, Any] | None = None
    async for line in response.aiter_lines():
        if not line.startswith(SSE_DATA):
            continue
        data = line[len(SSE_DATA) :].strip()
        if data == SSE_DONE:
            break
        chunk = _json(data.encode(), headers)
        if "error" in chunk:
            raise ProviderFailure(FailureKind.SERVER_ERROR, status=HTTPStatus.OK, headers=headers)
        usage = _chunk_usage(chunk) or usage
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            text = delta.get("content")
            if isinstance(text, str) and text:
                pieces.append(text)
                yield ProviderDelta(text=text)
            _add_tool_deltas(tools, delta.get("tool_calls"))
            finish_reason = choice.get("finish_reason") or finish_reason
    message = {
        "content": "".join(pieces),
        "tool_calls": [
            {"id": tool.get("id", ""), "function": tool} for _, tool in sorted(tools.items())
        ],
    }
    answer = {"choices": [{"message": message, "finish_reason": finish_reason}], "usage": usage}
    yield _reply(call, answer, headers)


def _add_tool_deltas(tools: dict[int, dict[str, str]], deltas: object) -> None:
    """Gather streamed tool calls: each delta adds to the call at its index."""
    if not isinstance(deltas, list):
        return
    for delta in deltas:
        if not isinstance(delta, dict):
            continue
        tool = tools.setdefault(int(delta.get("index", 0)), {"name": "", "arguments": ""})
        if delta.get("id"):
            tool["id"] = str(delta["id"])
        function = delta.get("function") or {}
        tool["name"] += str(function.get("name") or "")
        tool["arguments"] += str(function.get("arguments") or "")


def _chunk_usage(chunk: Mapping[str, Any]) -> Mapping[str, Any] | None:
    usage = chunk.get("usage")
    if isinstance(usage, dict):
        return usage
    extra = chunk.get("x_groq")
    nested = extra.get("usage") if isinstance(extra, dict) else None
    return nested if isinstance(nested, dict) else None


def _reply(
    call: ProviderCall, answer: Mapping[str, Any], headers: RateLimitHeaders | None
) -> ProviderReply:
    """Return a reply from a completion's JSON, refusing one without a usable answer."""
    choices = answer.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderFailure(FailureKind.EMPTY, status=HTTPStatus.OK, headers=headers)
    choice = choices[0]
    message = choice.get("message") or {}
    text = message.get("content") or ""
    tool_calls, bad = _tool_calls(message.get("tool_calls"))
    if not isinstance(text, str) or (not text.strip() and not tool_calls and not bad):
        raise ProviderFailure(FailureKind.EMPTY, status=HTTPStatus.OK, headers=headers)
    return ProviderReply(
        text=text,
        finish_reason=str(choice.get("finish_reason") or "stop"),
        usage=_usage(answer.get("usage") or {}),
        model=call.model.id,
        tool_calls=tuple(tool_calls),
        headers=headers,
        bad_tool_calls=tuple(bad),
    )


def _rejected_tool_calls(
    call: ProviderCall, response: httpx.Response, headers: RateLimitHeaders | None
) -> ProviderReply | None:
    """Return the reply a 400 `tool_use_failed` stands for; `None` for any other failure.

    The reply has no usable tool call and one bad tool call: Groq's validation message, cut to
    `TOOL_ERROR_MAX` characters. Its text is the model's raw output (`failed_generation`) when
    Groq sends it, its usage zero unless the body reports some.
    """
    if response.status_code != HTTPStatus.BAD_REQUEST:
        return None
    body = _error_body(response.content)
    error = None if body is None else body.get("error")
    if body is None or not isinstance(error, dict) or error.get("code") != TOOL_USE_FAILED:
        return None
    message = error.get("message")
    detail = message.strip() if isinstance(message, str) else ""
    generation = error.get("failed_generation")
    return ProviderReply(
        text=generation if isinstance(generation, str) else "",
        finish_reason=TOOL_CALLS_FINISH,
        usage=_usage(_chunk_usage(body) or {}),
        model=call.model.id,
        headers=headers,
        bad_tool_calls=((detail or TOOL_USE_FAILED_DETAIL)[:TOOL_ERROR_MAX],),
    )


def _error_body(content: bytes) -> dict[str, Any] | None:
    """Return a failed answer's JSON object; `None` when its body is not one."""
    try:
        value = json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _tool_calls(value: object) -> tuple[list[ToolCall], list[str]]:
    """Return the usable tool calls, and what was wrong with the others."""
    calls: list[ToolCall] = []
    bad: list[str] = []
    for index, item in enumerate(value if isinstance(value, list) else []):
        function = item.get("function") if isinstance(item, dict) else None
        if not isinstance(function, dict) or not function.get("name"):
            bad.append(f"tool call {index + 1}: no function name")
            continue
        name = str(function["name"])
        try:
            args = json.loads(function.get("arguments") or "{}")
        except json.JSONDecodeError:
            bad.append(f"{name}: the arguments are not JSON")
            continue
        if not isinstance(args, dict):
            bad.append(f"{name}: the arguments are not a JSON object")
            continue
        calls.append(ToolCall(id=str(item.get("id") or f"call-{index + 1}"), name=name, args=args))
    return calls, bad


def _json(content: bytes, headers: RateLimitHeaders | None) -> dict[str, Any]:
    """Return a body's JSON object; a body that is not one is an empty answer."""
    try:
        value = json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProviderFailure(FailureKind.EMPTY, status=HTTPStatus.OK, headers=headers) from exc
    if not isinstance(value, dict):
        raise ProviderFailure(FailureKind.EMPTY, status=HTTPStatus.OK, headers=headers)
    return value


def _usage(usage: Mapping[str, Any]) -> Usage:
    return Usage(
        input_tokens=_count(usage.get("prompt_tokens")),
        output_tokens=_count(usage.get("completion_tokens")),
    )


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
