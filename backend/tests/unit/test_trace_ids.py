"""Trace ids: a root span's trace is the id it is given; every other id is random and non-zero.

Spans go through Verve's provider into a temporary folder and are read back. The Langfuse case
points at a closed port on this machine and opens no span, so nothing is posted.
"""

import json
import secrets
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Final

import pytest

from verve.ai.tracing import (
    Tracing,
    configure_tracing,
    root_span,
    span,
    trace_link,
)
from verve.ai.tracing.ids import (
    ROOT_TRACES,
    ROOT_TRACES_KEPT,
    RootIdGenerator,
    RootTraces,
    opening_root,
)
from verve.core.config import AppProfile, TracingSettings

RUN: Final = uuid.UUID("0193f7a2-6a3c-7d4e-8000-000000000001")
CALL: Final = uuid.UUID("0193f7a2-6a3c-7d4e-8000-0000000000c0")


@pytest.fixture
def traced(tmp_path: Path) -> Iterator[Tracing]:
    tracing = configure_tracing(TracingSettings(_env_file=None, trace_dir=tmp_path), "verve-api")
    assert tracing is not None
    yield tracing
    tracing.shutdown()


def written(tracing: Tracing) -> list[dict[str, object]]:
    tracing.shutdown()
    assert tracing.directory is not None
    return [
        json.loads(line)
        for path in sorted(tracing.directory.glob("spans-*.jsonl"))
        for line in path.read_text().splitlines()
    ]


def test_inside_opening_root_the_trace_id_is_the_given_one_and_remembered() -> None:
    roots = RootTraces()
    generator = RootIdGenerator(roots)

    with opening_root(RUN):
        assert generator.generate_trace_id() == RUN.int

    assert RUN.int in roots
    assert len(roots) == 1


def test_outside_it_ids_are_random_non_zero_and_not_remembered() -> None:
    roots = RootTraces()
    generator = RootIdGenerator(roots)

    trace_ids = {generator.generate_trace_id() for _ in range(200)}
    span_ids = {generator.generate_span_id() for _ in range(200)}

    assert len(trace_ids) == 200
    assert len(span_ids) == 200
    assert all(0 < value < 2**128 for value in trace_ids)
    assert all(0 < value < 2**64 for value in span_ids)
    assert len(roots) == 0


def test_the_remembered_ids_are_bounded_and_the_oldest_go_first() -> None:
    roots = RootTraces(kept=3)
    for value in (1, 2, 3, 4):
        roots.add(value)
    roots.add(2)
    roots.add(5)

    assert [value in roots for value in (1, 2, 3, 4, 5)] == [False, True, False, True, True]
    assert ROOT_TRACES_KEPT == 4096


def test_a_run_s_trace_is_its_run_id_and_its_spans_are_children(traced: Tracing) -> None:
    with (
        root_span("copilot.run", trace_id=RUN, **{"verve.run_id": str(RUN)}),
        span("copilot.node", **{"verve.node": "route"}),
    ):
        pass

    lines = {str(line["name"]): line for line in written(traced)}
    run, node = lines["copilot.run"], lines["copilot.node"]
    assert run["trace_id"] == RUN.hex
    assert run["parent_span_id"] is None
    assert node["trace_id"] == RUN.hex
    assert node["parent_span_id"] == run["span_id"]
    assert RUN.int in ROOT_TRACES


def test_a_root_span_has_no_parent_even_inside_another_span(traced: Tracing) -> None:
    with (
        span("tool.call", **{"verve.tool": "people_search"}),
        root_span("mcp.request", trace_id=CALL, **{"verve.mcp.method": "tools/call"}),
    ):
        pass

    lines = {str(line["name"]): line for line in written(traced)}
    request = lines["mcp.request"]
    assert request["trace_id"] == CALL.hex
    assert request["parent_span_id"] is None
    assert lines["tool.call"]["trace_id"] != CALL.hex
    assert lines["tool.call"]["span_id"] != request["parent_span_id"]


def test_a_resumed_run_lands_in_the_same_trace(traced: Tracing) -> None:
    for status in ("waiting_approval", "completed"):
        with root_span("copilot.run", trace_id=RUN) as handle:
            handle.set(**{"verve.status": status})

    first, second = written(traced)
    assert first["trace_id"] == second["trace_id"] == RUN.hex
    assert first["span_id"] != second["span_id"]


def test_a_span_opened_after_the_root_block_gets_a_random_trace(traced: Tracing) -> None:
    with root_span("copilot.run", trace_id=RUN):
        pass
    with span("llm.call", **{"verve.purpose": "embed"}):
        pass

    lines = {str(line["name"]): line for line in written(traced)}
    assert lines["llm.call"]["trace_id"] != RUN.hex


def test_an_error_in_a_root_span_marks_it_with_the_class_only(traced: Tracing) -> None:
    with (
        pytest.raises(LookupError),
        root_span("copilot.run", trace_id=RUN),
    ):
        raise LookupError("priya.nair@example.com not found")

    [run] = written(traced)
    assert run["status"] == "error"
    assert dict(run["attributes"])["verve.error_class"] == "LookupError"  # type: ignore[call-overload]
    assert "example.com" not in json.dumps(run)


def test_without_tracing_a_root_span_does_nothing() -> None:
    assert configure_tracing(TracingSettings(_env_file=None), "verve-api") is None

    with root_span("copilot.run", trace_id=RUN) as handle:
        handle.set(**{"verve.status": "completed"})

    assert trace_link(RUN) is None


def test_export_alone_builds_the_provider_and_links_runs_to_their_traces() -> None:
    settings = TracingSettings(
        _env_file=None,
        app_profile=AppProfile.TEST,
        langfuse_public_key="pk-lf-" + secrets.token_hex(8),
        langfuse_secret_key="sk-lf-" + secrets.token_hex(16),
        langfuse_base_url="http://127.0.0.1:9",
        langfuse_project_id="verve-test",
    )

    tracing = configure_tracing(settings, "verve-api")
    assert tracing is not None
    try:
        assert tracing.directory is None
        assert tracing.export is settings
        assert trace_link(RUN) == (
            "http://127.0.0.1:9/project/verve-test/traces/0193f7a26a3c7d4e8000000000000001"
        )
    finally:
        tracing.shutdown()

    assert trace_link(RUN) is None
