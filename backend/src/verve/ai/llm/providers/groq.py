"""Groq's chat models, through its OpenAI-compatible API, with `httpx`.

One attempt per call: `POST {base_url}/chat/completions` with the model, the messages, the
temperature, `max_completion_tokens`, the tools, the response format and, for a reasoning model,
its effort with the reasoning text left out of the answer. A stream reads server-sent `data:`
lines until `[DONE]`, its usage from the last chunk. The rate-limit headers of every answer go
back to the gateway, which corrects its quotas from them; a failed attempt raises
`ProviderFailure`, and the gateway decides what follows.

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
from verve.ai.llm.types import ToolCall, Usage

CONNECT_TIMEOUT_SECONDS: Final = 5.0
COMPLETIONS_PATH: Final = "chat/completions"
SSE_DATA: Final = "data:"
SSE_DONE: Final = "[DONE]"
SCHEMA_NAME: Final = "answer"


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

        Raises:
            ProviderFailure: If the attempt failed: a status other than 2xx, a timeout, a
                connection error, or a 200 without a usable answer.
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
            raise failure_for_status(response.status_code, headers=headers)
        return _reply(call, _json(response.content, headers), headers)

    async def stream(self, call: ProviderCall) -> AsyncIterator[ProviderDelta | ProviderReply]:
        """Yield the answer piece by piece, then the whole reply once.

        Closing the generator closes the HTTP stream.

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
        "messages": [
            {"role": message.role.value, "content": message.content} for message in messages
        ],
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
    usage = answer.get("usage") or {}
    return ProviderReply(
        text=text,
        finish_reason=str(choice.get("finish_reason") or "stop"),
        usage=Usage(
            input_tokens=_count(usage.get("prompt_tokens")),
            output_tokens=_count(usage.get("completion_tokens")),
        ),
        model=call.model.id,
        tool_calls=tuple(tool_calls),
        headers=headers,
        bad_tool_calls=tuple(bad),
    )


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


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0
