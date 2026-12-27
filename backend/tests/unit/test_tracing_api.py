"""The tracing API every traced site calls: spans by name, and nothing at all without TRACE_DIR."""

from typing import get_args

import pytest

from verve.ai import tracing
from verve.ai.tracing import SpanHandle, SpanName, configure_tracing, span
from verve.ai.tracing.redact import ALLOWED_ATTRIBUTES, REDACTED_KEYS, mask_text, redact_log_event
from verve.core.config import TracingSettings


def test_the_traced_sites_are_named() -> None:
    assert get_args(SpanName) == (
        "mcp.request",
        "copilot.run",
        "copilot.node",
        "tool.call",
        "llm.call",
        "rag.retrieve",
        "analytics.answer",
    )


def test_without_a_trace_folder_tracing_is_not_configured() -> None:
    settings = TracingSettings(_env_file=None)

    assert settings.trace_dir is None
    assert configure_tracing(settings, "verve-api") is None
    assert configure_tracing(settings, "verve-worker") is None


def test_a_span_yields_a_handle_that_takes_attributes_and_an_error() -> None:
    with span("tool.call", **{"verve.tool": "get_leave_balances", "verve.attempt": 1}) as handle:
        assert isinstance(handle, SpanHandle)
        handle.set(**{"verve.status": "ok", "verve.degraded": False})
        handle.error("ToolError")


def test_a_span_lets_an_exception_through() -> None:
    with pytest.raises(LookupError), span("llm.call"):
        raise LookupError


def test_the_allowed_attributes_are_typed_and_namespaced() -> None:
    assert ALLOWED_ATTRIBUTES["verve.run_id"] is str
    assert ALLOWED_ATTRIBUTES["verve.latency_ms"] is int
    assert ALLOWED_ATTRIBUTES["verve.degraded"] is bool
    assert all(key.startswith("verve.") for key in ALLOWED_ATTRIBUTES)
    assert REDACTED_KEYS == "verve.redacted_keys"
    assert REDACTED_KEYS not in ALLOWED_ATTRIBUTES


def test_text_without_anything_to_hide_is_left_as_it_is() -> None:
    event = {"event": "mcp.request", "method": "tools/list", "status": "ok", "latency_ms": 12}

    assert mask_text("Leave balances for the year") == "Leave balances for the year"
    assert redact_log_event(None, "info", dict(event)) == event


def test_the_package_exports_its_api() -> None:
    assert {"span", "SpanHandle", "SpanName", "configure_tracing", "Tracing"} <= set(
        tracing.__all__
    )
