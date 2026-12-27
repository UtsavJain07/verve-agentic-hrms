"""The log processor: every string of every log line masked as a span's text is, headers dropped.

Credentials and secret values are made when the test runs.
"""

import json
import logging
import secrets
from collections.abc import Iterator
from io import StringIO
from typing import Final

import pytest
import structlog

from verve.ai.tracing.provider import configure_tracing
from verve.ai.tracing.redact import process_secrets, redact_log_event, use_secrets
from verve.core.config import AppProfile, TracingSettings
from verve.core.logging import configure_logging

PAT_PREFIX: Final = "vrv" + "_pat_"


class KeyedSettings(TracingSettings):
    """Settings with the secrets a process registers for its logs."""

    jwt_secret: str | None = None
    groq_api_key: str | None = None
    cloudflare_account_id: str | None = None


@pytest.fixture
def registered() -> Iterator[str]:
    before = process_secrets()
    value = secrets.token_urlsafe(24)
    use_secrets([value])
    yield value
    use_secrets(before)


def processed(**event: object) -> dict[str, object]:
    return dict(redact_log_event(None, "info", dict(event)))


def test_every_pattern_is_masked_in_every_string_value(registered: str) -> None:
    token = PAT_PREFIX + secrets.token_urlsafe(32)

    event = processed(
        event="call +91 98765 43210 about ABCDE1234F",
        person={"email": "priya.nair@example.com", "ids": ["1234 5678 9012", 42]},
        note=f"use {token} with {registered}",
        count=3,
        ok=True,
    )

    assert event == {
        "event": "call [phone] about [pan]",
        "person": {"email": "[email]", "ids": ["[aadhaar]", 42]},
        "note": "use [token] with [secret]",
        "count": 3,
        "ok": True,
    }


def test_authorization_and_cookie_keys_are_dropped_wherever_they_are() -> None:
    event = processed(
        event="request",
        authorization="Bearer abc",
        Cookie="session=1",
        headers={"Proxy-Authorization": "x", "set-cookie": "y", "accept": "json"},
    )

    assert event == {"event": "request", "headers": {"accept": "json"}}


def test_ordinary_lines_are_left_alone() -> None:
    event = processed(
        event="http_request",
        method="GET",
        path="/api/v1/leave/requests/0193f7a2-6a3c-7d4e-8f00-123456789abc",
        status=200,
        duration_ms=12.5,
        request_id="a1b2c3d4e5f60718293a4b5c6d7e8f90",
    )

    assert event["path"] == "/api/v1/leave/requests/0193f7a2-6a3c-7d4e-8f00-123456789abc"
    assert event["request_id"] == "a1b2c3d4e5f60718293a4b5c6d7e8f90"


def test_configuring_tracing_registers_the_processs_secrets_even_without_a_folder() -> None:
    before = process_secrets()
    key, short = secrets.token_urlsafe(24), "too-short"
    try:
        configure_tracing(
            KeyedSettings(_env_file=None, jwt_secret=key, groq_api_key=short), "verve-api"
        )

        assert process_secrets() == (key,)
    finally:
        use_secrets(before)


def test_the_cloudflare_account_id_is_masked_like_the_keys() -> None:
    before = process_secrets()
    account = secrets.token_hex(16)
    try:
        configure_tracing(KeyedSettings(_env_file=None, cloudflare_account_id=account), "verve-api")

        assert process_secrets() == (account,)
    finally:
        use_secrets(before)


def test_a_captured_log_line_is_masked(registered: str) -> None:
    stream = StringIO()
    configure_logging(AppProfile.TEST, stream=stream)
    jwt = "eyJ" + secrets.token_urlsafe(12) + "." + secrets.token_urlsafe(12) + ".sig0123456"

    structlog.get_logger("test").info(
        "note", text=f"PAN ABCDE1234F, phone 98765 43210, {jwt} and {registered}"
    )
    logging.getLogger("plain").warning("Aadhaar 1234 5678 9012 of priya.nair@example.com")

    first, second = (json.loads(line) for line in stream.getvalue().splitlines())
    assert "ABCDE1234F" not in first["text"]
    assert "98765 43210" not in first["text"]
    assert jwt not in first["text"]
    assert registered not in first["text"]
    assert second["event"] == "Aadhaar [aadhaar] of [redacted]"
