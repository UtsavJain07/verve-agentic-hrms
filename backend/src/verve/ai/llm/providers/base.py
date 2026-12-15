"""What a model provider does for the gateway: chat, embed, rerank.

The gateway picks the model, waits for quota and hands a provider one attempt at a time; the
provider makes that one call and answers in the types below. Providers never retry, fail over,
record or log what was said: the gateway does all of that.

A provider whose attempt fails raises `ProviderFailure` with what went wrong (`FailureKind`):
the gateway decides from it whether to wait and try again, move to the next model, or give up.
HTTP providers turn a status code into a failure with `failure_for_status`, and read a reply's
rate-limit headers with `rate_limit_headers`. Messages carry no URL, key or text of the call.
"""

import math
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from typing import Any, Final, Protocol, runtime_checkable

from verve.ai.llm.registry import ModelSpec
from verve.ai.llm.types import LLMRequest, Message, ToolCall, Usage

CHAT_TIMEOUT_SECONDS: Final = 30.0
FIRST_TOKEN_TIMEOUT_SECONDS: Final = 15.0
# One part of a duration such as `2m59.56s`, `7.66s`, `1h2m` or `250ms`.
DURATION_PART: Final = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
SECONDS_PER: Final = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
# The statuses that mean the request itself is wrong, so no other attempt can succeed.
INVALID_REQUEST_STATUSES: Final = frozenset(
    {HTTPStatus.BAD_REQUEST, HTTPStatus.REQUEST_ENTITY_TOO_LARGE, HTTPStatus.UNPROCESSABLE_ENTITY}
)
REFUSED_STATUSES: Final = frozenset({HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN})


class FailureKind(StrEnum):
    """What went wrong with one attempt."""

    RATE_LIMITED = "rate_limited"  # 429: wait `retry_after`, or move on
    SERVER_ERROR = "server_error"  # 5xx: back off and try again
    TIMEOUT = "timeout"  # no answer in time: back off and try again
    CONNECTION = "connection"  # the provider could not be reached: back off and try again
    EMPTY = "empty"  # 200 without a usable answer: back off and try again
    INVALID_REQUEST = "invalid_request"  # 400, 413, 422 and other 4xx: give up at once
    REFUSED = "refused"  # 401, 403: the credentials are refused
    NOT_FOUND = "not_found"  # 404: the model is gone


class ProviderFailure(Exception):
    """One attempt at a provider failed.

    Args:
        kind: What went wrong.
        status: The HTTP status, when there was one.
        retry_after: The seconds the provider asked to wait, sent with a 429.
        headers: The reply's rate-limit headers, when it had any.
    """

    def __init__(
        self,
        kind: FailureKind,
        *,
        status: int | None = None,
        retry_after: float | None = None,
        headers: "RateLimitHeaders | None" = None,
    ) -> None:
        self.kind = kind
        self.status = status
        self.retry_after = retry_after
        self.headers = headers
        detail = kind.value if status is None else f"{kind.value} (HTTP {status})"
        super().__init__(f"The provider's attempt failed: {detail}.")


@dataclass(frozen=True, slots=True)
class RateLimitHeaders:
    """A provider's rate-limit headers, as one answer carried them.

    Attributes:
        limit_requests: Requests allowed per day.
        remaining_requests: Requests left today.
        reset_requests: Seconds until the day's request count starts again.
        limit_tokens: Tokens allowed per minute.
        remaining_tokens: Tokens left in this minute.
        reset_tokens: Seconds until the minute's token count starts again.
        retry_after: Seconds to wait before trying again, sent with a 429.
    """

    limit_requests: int | None = None
    remaining_requests: int | None = None
    reset_requests: float | None = None
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_tokens: float | None = None
    retry_after: float | None = None


@dataclass(frozen=True, slots=True)
class ProviderCall:
    """One attempt at a chat call, as the gateway hands it to a provider.

    Attributes:
        request: The caller's request: its purpose, tools, temperature and longest answer.
        model: The model this attempt goes to.
        messages: What is sent: the rendered prompt's messages, then the request's own.
        response_schema: The strict JSON schema of a structured call; `None` for plain text.
        timeout: Seconds the whole call may take.
        first_token_timeout: Seconds a stream may wait for its first piece.
    """

    request: LLMRequest
    model: ModelSpec
    messages: tuple[Message, ...]
    response_schema: Mapping[str, Any] | None = None
    timeout: float = CHAT_TIMEOUT_SECONDS
    first_token_timeout: float = FIRST_TOKEN_TIMEOUT_SECONDS


@dataclass(frozen=True, slots=True)
class ProviderReply:
    """A provider's whole answer to a chat call, or the end of a streamed one.

    Attributes:
        text: The answer.
        finish_reason: Why the model stopped, such as `stop` or `length`.
        usage: The tokens used, as the provider counts them.
        model: The model that answered.
        tool_calls: The tools it asks to call, with arguments that are JSON objects.
        headers: The rate-limit headers of the answer, when it had any.
        bad_tool_calls: What was wrong with each tool call left out of `tool_calls`: arguments
            that were not a JSON object, such as `search: not JSON`, or the provider's message on
            arguments that did not match the tool's parameters (which may quote the bad value).
    """

    text: str
    finish_reason: str
    usage: Usage
    model: str
    tool_calls: tuple[ToolCall, ...] = ()
    headers: RateLimitHeaders | None = None
    bad_tool_calls: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ProviderDelta:
    """The next piece of a streamed answer.

    Attributes:
        text: The piece.
    """

    text: str


@dataclass(frozen=True, slots=True)
class ProviderVectors:
    """A provider's vectors, one per text, in the texts' order.

    Attributes:
        vectors: The vectors.
        headers: The rate-limit headers of the answer, when it had any.
    """

    vectors: list[list[float]]
    headers: RateLimitHeaders | None = None


@dataclass(frozen=True, slots=True)
class ProviderScores:
    """A provider's scores, one per passage, in the passages' order.

    Attributes:
        scores: The scores as the model gives them, before the registry's transform.
        headers: The rate-limit headers of the answer, when it had any.
    """

    scores: list[float]
    headers: RateLimitHeaders | None = None


class ChatProvider(Protocol):
    """Answers chat calls."""

    name: str

    async def chat(self, call: ProviderCall) -> ProviderReply:
        """Return the whole answer to one call."""

    def stream(self, call: ProviderCall) -> AsyncIterator[ProviderDelta | ProviderReply]:
        """Yield the answer piece by piece, then the whole reply once."""


class EmbedProvider(Protocol):
    """Turns texts into vectors."""

    name: str

    async def embed(
        self,
        model: ModelSpec,
        texts: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - the provider's HTTP client applies it
    ) -> ProviderVectors:
        """Return one vector per text, in their order."""


class RerankProvider(Protocol):
    """Scores how well passages answer a query."""

    name: str

    async def rerank(
        self,
        model: ModelSpec,
        query: str,
        passages: Sequence[str],
        *,
        timeout: float,  # noqa: ASYNC109 - the provider's HTTP client applies it
    ) -> ProviderScores:
        """Return one score per passage, in their order."""


@runtime_checkable
class Closable(Protocol):
    """A provider that holds connections, which the gateway closes when it closes."""

    async def aclose(self) -> None:
        """Close the provider's connections."""


def failure_for_status(status: int, *, headers: RateLimitHeaders | None = None) -> ProviderFailure:
    """Return the failure an HTTP status other than 2xx means.

    Args:
        status: The reply's status.
        headers: The reply's rate-limit headers; a 429's `retry-after` is taken from them.

    Returns:
        The failure, for the provider to raise.
    """
    retry_after = None if headers is None else headers.retry_after
    if status == HTTPStatus.TOO_MANY_REQUESTS:
        kind = FailureKind.RATE_LIMITED
    elif status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        kind = FailureKind.SERVER_ERROR
    elif status in REFUSED_STATUSES:
        kind = FailureKind.REFUSED
    elif status == HTTPStatus.NOT_FOUND:
        kind = FailureKind.NOT_FOUND
    elif status == HTTPStatus.REQUEST_TIMEOUT:
        kind = FailureKind.TIMEOUT
    else:
        kind = FailureKind.INVALID_REQUEST
    return ProviderFailure(kind, status=status, retry_after=retry_after, headers=headers)


def rate_limit_headers(headers: Mapping[str, str]) -> RateLimitHeaders | None:
    """Read the rate-limit headers of a reply, as Groq sends them.

    `x-ratelimit-limit-requests` and `x-ratelimit-remaining-requests` count the day,
    `x-ratelimit-limit-tokens` and `x-ratelimit-remaining-tokens` the minute; the resets are
    durations such as `2m59.56s`; `retry-after` is seconds and comes with a 429. A header that
    is missing or cannot be read is left out.

    Args:
        headers: The reply's headers, looked up without regard to case.

    Returns:
        The headers read, or `None` when the reply had none of them.
    """
    lowered = {name.lower(): value for name, value in headers.items()}
    read = RateLimitHeaders(
        limit_requests=_count(lowered.get("x-ratelimit-limit-requests")),
        remaining_requests=_count(lowered.get("x-ratelimit-remaining-requests")),
        reset_requests=parse_duration(lowered.get("x-ratelimit-reset-requests")),
        limit_tokens=_count(lowered.get("x-ratelimit-limit-tokens")),
        remaining_tokens=_count(lowered.get("x-ratelimit-remaining-tokens")),
        reset_tokens=parse_duration(lowered.get("x-ratelimit-reset-tokens")),
        retry_after=parse_duration(lowered.get("retry-after")),
    )
    return None if read == RateLimitHeaders() else read


def parse_duration(text: str | None) -> float | None:
    """Return the seconds a duration names: `7.66s`, `2m59.56s`, `1h2m`, `250ms` or `30`.

    Args:
        text: The duration; a bare number is seconds.

    Returns:
        The seconds, or `None` when the text is missing or not a duration.
    """
    if text is None:
        return None
    value = text.strip()
    try:
        seconds = float(value)
    except ValueError:
        parts = DURATION_PART.findall(value)
        if not parts or "".join(number + unit for number, unit in parts) != value:
            return None
        seconds = sum(float(number) * SECONDS_PER[unit] for number, unit in parts)
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _count(text: str | None) -> int | None:
    if text is None or not text.strip().isdigit():
        return None
    return int(text.strip())
