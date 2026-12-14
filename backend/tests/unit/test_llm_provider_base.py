"""What HTTP providers share: reading rate-limit headers and telling failures apart."""

import pytest

from verve.ai.llm.providers.base import (
    FailureKind,
    RateLimitHeaders,
    failure_for_status,
    parse_duration,
    rate_limit_headers,
)


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("7.66s", 7.66),
        ("2m59.56s", 179.56),
        ("1h2m", 3720.0),
        ("250ms", 0.25),
        ("30", 30.0),
        (" 1.5 ", 1.5),
    ],
)
def test_durations_read_as_seconds(text: str, seconds: float) -> None:
    assert parse_duration(text) == pytest.approx(seconds)


@pytest.mark.parametrize("text", [None, "", "soon", "2 m", "5s later", "-3", "nan", "inf"])
def test_what_is_not_a_duration_reads_as_nothing(text: str | None) -> None:
    assert parse_duration(text) is None


def test_groq_headers_read_as_the_day_and_the_minute() -> None:
    headers = {
        "X-RateLimit-Limit-Requests": "1000",
        "x-ratelimit-remaining-requests": "998",
        "x-ratelimit-reset-requests": "2m59.56s",
        "x-ratelimit-limit-tokens": "8000",
        "x-ratelimit-remaining-tokens": "7412",
        "x-ratelimit-reset-tokens": "7.66s",
        "content-type": "application/json",
    }

    assert rate_limit_headers(headers) == RateLimitHeaders(
        limit_requests=1000,
        remaining_requests=998,
        reset_requests=pytest.approx(179.56),
        limit_tokens=8000,
        remaining_tokens=7412,
        reset_tokens=pytest.approx(7.66),
    )


def test_a_429_carries_its_retry_after_and_unreadable_headers_are_left_out() -> None:
    headers = rate_limit_headers({"retry-after": "12", "x-ratelimit-limit-tokens": "lots"})

    assert headers == RateLimitHeaders(retry_after=12.0)
    failure = failure_for_status(429, headers=headers)
    assert (failure.kind, failure.status, failure.retry_after) == (
        FailureKind.RATE_LIMITED,
        429,
        12.0,
    )
    assert rate_limit_headers({"content-type": "application/json"}) is None


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (429, FailureKind.RATE_LIMITED),
        (500, FailureKind.SERVER_ERROR),
        (503, FailureKind.SERVER_ERROR),
        (401, FailureKind.REFUSED),
        (403, FailureKind.REFUSED),
        (404, FailureKind.NOT_FOUND),
        (408, FailureKind.TIMEOUT),
        (400, FailureKind.INVALID_REQUEST),
        (413, FailureKind.INVALID_REQUEST),
        (422, FailureKind.INVALID_REQUEST),
    ],
)
def test_each_status_is_one_kind_of_failure(status: int, kind: FailureKind) -> None:
    failure = failure_for_status(status)

    assert failure.kind is kind
    assert failure.retry_after is None
    assert str(failure) == f"The provider's attempt failed: {kind.value} (HTTP {status})."
