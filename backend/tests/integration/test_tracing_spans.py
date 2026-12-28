"""The spans of real work on a copy of the demo company: Vera, MCP, search, analytics, the API.

Tracing writes to a temporary folder through Verve's own provider. A collector added to that
provider also sees every span before the redacting exporter does, so the tests can tell that no
library added spans of its own and that the allow-list at the call already kept every attribute
clean (the exporter had nothing to drop). A run's trace id is its run id, and an MCP request's
its call id, refused requests included.
"""

import json
import secrets
import uuid
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any, Final

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, Span

from testkit import AppRunner, LogCapture, SettingsMaker
from testkit.analytics import analytics_deps_on
from testkit.copilot import J7_MESSAGE
from testkit.copilot_runs import ask, copilot_on, events_of, status_of
from testkit.databases import Database
from testkit.mcp import READ_WRITE, approve, client, complete, create_token, post
from testkit.rls import persona_principals
from verve.ai.analytics.answer import answer_question
from verve.ai.analytics.models import AnalyticsQueryChannel
from verve.ai.copilot import runs
from verve.ai.copilot.graph import GRAPH
from verve.ai.llm import Gateway
from verve.ai.tracing import Tracing, configure_tracing
from verve.ai.tracing.redact import ALLOWED_ATTRIBUTES, REDACTED_KEYS, SPAN_NAMES
from verve.core.config import AppProfile, TracingSettings
from verve.main import create_app
from verve.modules.identity.schemas import Persona

POLICY_QUESTION: Final = "How is the on-call rotation staffed under the policy?"
ANALYTICS_QUESTION: Final = "Attrition by department, last two quarters"
# Text shorter than this (a leave type's code, a count) could appear in a span by chance.
SCANNED_LENGTH: Final = 8
# A change over MCP: Priya asks for two days of casual leave and approves it in the form.
MCP_LEAVE: Final = {
    "leave_type": "CL",
    "start_date": "2026-10-29",
    "end_date": "2026-10-30",
    "reason": "Family function far away",
}


class Collector:
    """A span processor that keeps every span that ends, before any exporter sees it."""

    def __init__(self) -> None:
        self.ended: list[ReadableSpan] = []

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        """Nothing to do when a span starts."""

    def on_end(self, span: ReadableSpan) -> None:
        self.ended.append(span)

    def shutdown(self) -> None:
        """Nothing to close."""

    def force_flush(self, timeout_millis: int = 30_000) -> bool:  # noqa: ARG002
        return True


@pytest.fixture
def traced(tmp_path: Path) -> Iterator[tuple[Tracing, Collector]]:
    tracing = configure_tracing(TracingSettings(_env_file=None, trace_dir=tmp_path), "verve-api")
    assert tracing is not None
    assert tracing.provider is not None
    collector = Collector()
    tracing.provider.add_span_processor(collector)
    yield tracing, collector
    tracing.shutdown()


def written(tracing: Tracing) -> list[dict[str, Any]]:
    tracing.shutdown()
    assert tracing.directory is not None
    return [
        json.loads(line)
        for path in span_files(tracing.directory)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def span_files(folder: Path) -> list[Path]:
    return sorted(folder.glob("spans-*.jsonl"))


def strings_in(value: object) -> Iterator[str]:
    """Every string inside an event's data, however deep."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings_in(item)


def assert_clean(spans: list[dict[str, Any]], collector: Collector, texts: set[str]) -> None:
    """Only Verve's spans, only allowed keys, nothing dropped late, none of the given texts."""
    assert {span.name for span in collector.ended} <= SPAN_NAMES
    assert all(set(span["attributes"]) <= set(ALLOWED_ATTRIBUTES) for span in spans)
    assert all(REDACTED_KEYS not in span["attributes"] for span in spans)
    dumped = json.dumps(spans, ensure_ascii=False)
    leaked = sorted(text for text in texts if len(text) >= SCANNED_LENGTH and text in dumped)
    assert leaked == []


async def test_a_vera_run_traces_its_nodes_and_model_calls_under_the_run(
    company: Database, traced: tuple[Tracing, Collector]
) -> None:
    tracing, collector = traced
    priya = persona_principals(company.owner_url)[Persona.PRIYA]
    async with copilot_on(company, graph=GRAPH) as test:
        run_id = await ask(test.sessions, priya, J7_MESSAGE)
        await runs.execute_turn(test.deps, run_id)
    events = events_of(company, run_id)

    spans = written(tracing)
    by_name: dict[str, list[dict[str, Any]]] = {}
    for span in spans:
        by_name.setdefault(span["name"], []).append(span)
    [run] = by_name["copilot.run"]
    assert run["parent_span_id"] is None
    assert run["trace_id"] == run_id.hex
    assert run["attributes"]["verve.run_id"] == str(run_id)
    assert run["attributes"]["verve.status"] == status_of(company, run_id).value
    assert "verve.thread_id" in run["attributes"]
    nodes = by_name["copilot.node"]
    assert all(node["parent_span_id"] == run["span_id"] for node in nodes)
    completed = [data["node"] for _, kind, data in events if kind == "node.completed"]
    assert sorted(node["attributes"]["verve.node"] for node in nodes) == sorted(completed)
    assert all(node["attributes"]["verve.run_id"] == str(run_id) for node in nodes)
    model_calls = by_name["llm.call"]
    parents = {span["span_id"] for span in spans if span["name"] != "llm.call"}
    assert model_calls
    assert all(call["parent_span_id"] in parents for call in model_calls)
    assert {call["attributes"]["verve.purpose"] for call in model_calls} >= {"route", "synthesize"}
    assert all(call["attributes"]["verve.cassette"] == "none" for call in model_calls)
    # Each tool the run called is traced under the node that called it.
    called = [data["tool"] for _, kind, data in events if kind == "tool.called"]
    tool_calls = by_name.get("tool.call", [])
    node_ids = {node["span_id"] for node in nodes}
    assert called
    assert sorted(call["attributes"]["verve.tool"] for call in tool_calls) == sorted(called)
    assert all(call["parent_span_id"] in node_ids for call in tool_calls)
    assert len({span["trace_id"] for span in spans}) == 1
    assert isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider)
    said = {text for _, _, data in events for text in strings_in(data)} - {str(run_id)}
    ids_and_names = {str(value) for span in spans for value in span["attributes"].values()}
    assert_clean(spans, collector, {J7_MESSAGE, *(said - ids_and_names)})


async def test_an_mcp_write_traces_each_request_and_the_tool_under_the_proposal(
    api: httpx.AsyncClient,
    as_: Callable[[Persona], dict[str, str]],
    company_app: FastAPI,
    traced: tuple[Tracing, Collector],
) -> None:
    tracing, collector = traced
    token, _ = await create_token(api, as_(Persona.PRIYA), scopes=READ_WRITE)
    async with client(company_app, token) as mcp:
        done = complete(await mcp.call_tool("request_leave", MCP_LEAVE, answer=approve()))
    assert done.structured_content["status"] == "executed"

    spans = sorted(written(tracing), key=lambda span: span["start_ns"])
    proposal, answer = [span for span in spans if span["name"] == "mcp.request"]
    # Two requests, each its own trace: the call that proposed the change, then its answer.
    assert proposal["parent_span_id"] is None
    assert answer["parent_span_id"] is None
    assert proposal["trace_id"] != answer["trace_id"]
    for request in (proposal, answer):
        assert request["attributes"]["verve.mcp.method"] == "tools/call"
        # The request's trace is its call id, which also keys its activity row.
        call_id = uuid.UUID(request["attributes"]["verve.mcp_call_id"])
        assert request["trace_id"] == call_id.hex
        assert isinstance(request["attributes"]["verve.latency_ms"], int)
    assert proposal["attributes"]["verve.status"] == "input_required"
    # The tool ran once, to propose the change, under the request that asked for it.
    [tool] = [span for span in spans if span["name"] == "tool.call"]
    assert tool["parent_span_id"] == proposal["span_id"]
    assert tool["trace_id"] == proposal["trace_id"]
    assert tool["attributes"] == {
        "verve.tool": "request_leave",
        "verve.effect": "write",
        "verve.status": "ok",
    }
    assert {span["name"] for span in spans} == {"mcp.request", "tool.call"}
    assert_clean(spans, collector, {token, MCP_LEAVE["reason"]})


async def test_a_refused_mcp_request_still_opens_a_trace_of_its_own(
    api: httpx.AsyncClient, traced: tuple[Tracing, Collector]
) -> None:
    tracing, collector = traced

    # A token of the right shape that was never issued.
    refused = await post(api, "vrv" + "_pat_" + secrets.token_urlsafe(32), "tools/list")

    assert refused.status_code == 401
    [request] = written(tracing)
    assert request["name"] == "mcp.request"
    assert request["parent_span_id"] is None
    assert request["attributes"]["verve.status"] == "unauthenticated"
    # No activity row, so no call id is recorded; the trace still has a minted UUIDv7 id.
    assert "verve.mcp_call_id" not in request["attributes"]
    assert uuid.UUID(hex=request["trace_id"]).version == 7
    assert_clean([request], collector, set())


async def test_a_policy_search_traces_its_retrieval_and_the_models_it_asked(
    company: Database, traced: tuple[Tracing, Collector]
) -> None:
    tracing, collector = traced
    arjun = persona_principals(company.owner_url)[Persona.ARJUN]
    async with copilot_on(company, graph=GRAPH) as test:
        run_id = await ask(test.sessions, arjun, POLICY_QUESTION)
        await runs.execute_turn(test.deps, run_id)
    events = events_of(company, run_id)

    spans = written(tracing)
    [retrieval] = [span for span in spans if span["name"] == "rag.retrieve"]
    ids = {span["span_id"]: span for span in spans}
    assert ids[retrieval["parent_span_id"]]["name"] in {"copilot.node", "tool.call"}
    assert retrieval["attributes"]["verve.results"] > 0
    assert retrieval["attributes"]["verve.degraded"] is False
    inside = [span for span in spans if span["parent_span_id"] == retrieval["span_id"]]
    # The reranker at least; the question's embedding too unless it was cached.
    assert inside
    assert {span["name"] for span in inside} == {"llm.call"}
    assert {span["attributes"]["verve.purpose"] for span in inside} == {"retrieve"}
    passages = {text for _, _, data in events for text in strings_in(data) if " " in text}
    assert_clean(spans, collector, {POLICY_QUESTION, *passages})


async def test_an_analytics_question_traces_its_answer_and_its_sql_call(
    company: Database, traced: tuple[Tracing, Collector]
) -> None:
    tracing, collector = traced
    meera = persona_principals(company.owner_url)[Persona.MEERA]
    async with analytics_deps_on(company.app_url, Gateway.fake()) as deps:
        outcome = await answer_question(
            deps, meera, ANALYTICS_QUESTION, channel=AnalyticsQueryChannel.UI
        )

    spans = written(tracing)
    [answer] = [span for span in spans if span["name"] == "analytics.answer"]
    assert answer["parent_span_id"] is None
    assert answer["attributes"] == {
        "verve.channel": "ui",
        "verve.status": outcome.status.value,
        "verve.attempt": outcome.attempts,
    }
    calls = [span for span in spans if span["name"] == "llm.call"]
    assert [call["attributes"]["verve.purpose"] for call in calls] == ["sql"]
    assert all(call["parent_span_id"] == answer["span_id"] for call in calls)
    assert outcome.sql is not None
    said = {str(value) for row in outcome.rows for value in row}
    assert_clean(
        spans,
        collector,
        {ANALYTICS_QUESTION, outcome.sql, outcome.explanation or "", *said},
    )


async def test_the_api_adds_no_span_of_its_own_even_when_told_to(
    make_settings: SettingsMaker,
    company: Database,
    logs: LogCapture,
    run_app: AppRunner,
    tmp_path: Path,
    anchor: date,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://127.0.0.1:9")
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "otlp")
    settings = make_settings(
        app_profile=AppProfile.TEST,
        app_anchor_date=anchor,
        database_url=company.app_url,
        trace_dir=tmp_path,
    )
    app: FastAPI = create_app(settings)
    logs.start()
    collector = Collector()

    async with run_app(app) as client:
        tracing: Tracing | None = app.state.tracing
        assert tracing is not None
        assert tracing.provider is not None
        tracing.provider.add_span_processor(collector)
        statuses = [
            (await client.get(path)).status_code
            for path in ("/health/live", "/api/v1/people?email=priya@example.com", "/nowhere")
        ]

    assert statuses == [200, 401, 404]
    assert collector.ended == []
    assert isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider)
    assert span_files(tmp_path) == []
