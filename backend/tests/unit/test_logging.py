"""Structured JSON logs and redaction of secrets and personal data."""

import json
import logging
import secrets
import uuid
from collections.abc import Iterator
from datetime import date
from io import StringIO
from typing import Any

import pytest
import structlog

from verve.core.config import AppProfile
from verve.core.logging import REDACTED, configure_logging, redact_text, redact_value


class Terminal(StringIO):
    """A text stream that claims to be a terminal."""

    def isatty(self) -> bool:
        return True


class Labelled:
    """An object whose text form holds personal data."""

    def __str__(self) -> str:
        return "owner jane.doe@example.com"


def fail_to_connect(password: str) -> None:
    raise RuntimeError(f"cannot reach postgresql://verve:{password}@db/verve")


@pytest.fixture
def foreign_handler() -> Iterator[logging.Handler]:
    handler = logging.NullHandler()
    logging.getLogger().addHandler(handler)
    yield handler
    logging.getLogger().removeHandler(handler)


@pytest.mark.parametrize(
    "key",
    [
        "password",
        "db_password",
        "passwd",
        "pwd",
        "secret",
        "client_secret",
        "token",
        "access_token",
        "authorization",
        "Authorization",
        "cookie",
        "set_cookies",
        "credentials",
        "api_key",
        "apikey",
        "x-api-key",
        "private_key",
        "access_key",
    ],
)
def test_values_under_sensitive_keys_are_redacted(key: str) -> None:
    assert redact_value(key, "anything") == REDACTED
    assert redact_value(key, {"nested": "value"}) == REDACTED


@pytest.mark.parametrize("key", ["path", "status", "max_tokens", "tokens_used", "secretary"])
def test_values_under_ordinary_keys_are_kept(key: str) -> None:
    assert redact_value(key, "plain text") == "plain text"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "connect to postgresql://verve:{secret}@db.example.com:5432/verve",
            "connect to postgresql://verve:[redacted]@db.example.com:5432/verve",
        ),
        ("redis://:{secret}@cache:6379/0", "redis://:[redacted]@cache:6379/0"),
        ("Authorization: Bearer {secret}.abc-def", "Authorization: Bearer [redacted]"),
        ("jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.{secret}", "jwt [redacted]"),
        ("token vrv_pat_{secret}", "token [redacted]"),
        ("mail jane.doe+hr@example.com today", "mail [redacted] today"),
        ("nothing to hide here", "nothing to hide here"),
    ],
)
def test_secrets_and_emails_inside_text_are_redacted(text: str, expected: str) -> None:
    assert redact_text(text.format(secret=secrets.token_hex(8))) == expected


def test_containers_are_redacted_recursively() -> None:
    password = secrets.token_hex(8)
    value = {
        "user": {"email": "jane.doe@example.com", "password": password, "id": 7},
        "tags": ("hr", f"url postgresql://u:{password}@db/x"),
        "seen": {"x"},
    }

    assert redact_value("payload", value) == {
        "user": {"email": REDACTED, "password": REDACTED, "id": 7},
        "tags": ["hr", "url postgresql://u:[redacted]@db/x"],
        "seen": ["x"],
    }


@pytest.mark.parametrize(
    "value", [None, True, 3, 2.5, date(2026, 10, 26), uuid.UUID(int=1)], ids=repr
)
def test_values_that_cannot_hold_text_are_kept(value: Any) -> None:
    assert redact_value("value", value) == value


def test_other_objects_are_logged_as_redacted_text() -> None:
    assert redact_value("owner", Labelled()) == f"owner {REDACTED}"


def test_records_are_json_lines_with_level_logger_and_utc_time() -> None:
    stream = StringIO()
    configure_logging(AppProfile.PROD, stream=stream)
    password = secrets.token_hex(8)

    structlog.get_logger("verve.test").info("employee_created", count=3, password=password)

    record = json.loads(stream.getvalue())
    assert record["event"] == "employee_created"
    assert record["count"] == 3
    assert record["password"] == REDACTED
    assert record["level"] == "info"
    assert record["logger"] == "verve.test"
    assert record["timestamp"].endswith("Z")
    assert password not in stream.getvalue()


def test_standard_library_and_server_logs_share_the_format() -> None:
    stream = StringIO()
    configure_logging(AppProfile.PROD, stream=stream)

    logging.getLogger("alembic.runtime.migration").info("Running upgrade %s", "0001")
    logging.getLogger("uvicorn.error").warning("Lost connection to jane@example.com")

    first, second = (json.loads(line) for line in stream.getvalue().splitlines())
    assert first["event"] == "Running upgrade 0001"
    assert first["level"] == "info"
    assert first["logger"] == "alembic.runtime.migration"
    assert second["event"] == f"Lost connection to {REDACTED}"
    assert second["level"] == "warning"


def test_tracebacks_are_redacted() -> None:
    stream = StringIO()
    configure_logging(AppProfile.PROD, stream=stream)
    password = secrets.token_hex(8)

    try:
        fail_to_connect(password)
    except RuntimeError:
        structlog.get_logger("verve.test").exception("migration_failed")

    record = json.loads(stream.getvalue())
    assert "Traceback" in record["exception"]
    assert "postgresql://verve:[redacted]@db/verve" in record["exception"]
    assert password not in stream.getvalue()


def test_bound_context_is_added_to_records() -> None:
    stream = StringIO()
    configure_logging(AppProfile.PROD, stream=stream)

    with structlog.contextvars.bound_contextvars(request_id="req-12345678"):
        structlog.get_logger("verve.test").info("inside")

    assert json.loads(stream.getvalue())["request_id"] == "req-12345678"


def test_dev_profile_on_a_terminal_gets_the_console_format() -> None:
    stream = Terminal()
    configure_logging(AppProfile.DEV, stream=stream)
    password = secrets.token_hex(8)

    structlog.get_logger("verve.test").info("hello", password=password)

    output = stream.getvalue()
    assert not output.startswith("{")
    assert "hello" in output
    assert REDACTED in output
    assert password not in output


def test_dev_profile_without_a_terminal_writes_json() -> None:
    stream = StringIO()
    configure_logging(AppProfile.DEV, stream=stream)

    structlog.get_logger("verve.test").info("hello")

    assert json.loads(stream.getvalue())["event"] == "hello"


def test_configuring_again_replaces_only_its_own_handler(
    foreign_handler: logging.Handler,
) -> None:
    configure_logging(AppProfile.TEST, stream=StringIO())
    configure_logging(AppProfile.TEST, stream=StringIO())

    handlers = logging.getLogger().handlers
    assert [handler.get_name() for handler in handlers].count("verve") == 1
    assert foreign_handler in handlers
    assert logging.getLogger("uvicorn.error").propagate
    assert not logging.getLogger("uvicorn.error").handlers


@pytest.mark.parametrize("name", ["httpx", "httpcore"])
def test_the_http_clients_request_lines_are_left_out_and_its_warnings_kept(name: str) -> None:
    stream = StringIO()
    configure_logging(AppProfile.TEST, stream=stream)

    logging.getLogger(name).info('HTTP Request: POST https://api.example.com/v1/run "200 OK"')
    logging.getLogger(name).warning("connection pool is full")

    [line] = stream.getvalue().splitlines()
    assert json.loads(line)["event"] == "connection pool is full"


def test_uvicorn_access_log_is_silenced() -> None:
    stream = StringIO()
    configure_logging(AppProfile.TEST, stream=stream)

    logging.getLogger("uvicorn.access").info('127.0.0.1 - "GET /health/live" 200')

    assert stream.getvalue() == ""
