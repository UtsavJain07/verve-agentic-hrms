"""The Prometheus text format (0.0.4), read back by a strict parser.

The parser accepts only what the format allows: `# HELP` and `# TYPE` once per family and before
its samples, sample names that belong to their family's type, escaped label values, histogram
buckets that are cumulative and end in `+Inf` equal to `_count`.
"""

import math
import re
import secrets
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Final

import pytest

from verve.core.config import TracingSettings
from verve.metrics import Metrics, configure_metrics
from verve.metrics.instruments import BUCKETS, BY_NAME
from verve.metrics.render import (
    CONTENT_TYPE,
    escape_label_value,
    render_text,
    scrape_allowed,
)

NAME: Final = r"[a-zA-Z_:][a-zA-Z0-9_:]*"
HELP_LINE: Final = re.compile(rf"# HELP ({NAME}) (.*)")
TYPE_LINE: Final = re.compile(rf"# TYPE ({NAME}) (counter|gauge|histogram|summary|untyped)")
LABEL: Final = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\\n]|\\\\|\\"|\\n)*)"')
SAMPLE: Final = re.compile(rf"({NAME})(?:\{{(.*)\}})? (\S+)")
VALUE: Final = re.compile(r"[+-]?(?:\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|Inf)|NaN")
SUFFIXES: Final = {
    "counter": ("",),
    "gauge": ("",),
    "histogram": ("_bucket", "_sum", "_count"),
}


@dataclass
class Family:
    name: str
    help: str = ""
    type: str = ""
    samples: list[tuple[str, dict[str, str], float]] = field(default_factory=list)


def unescape(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: {"n": "\n"}.get(m.group(1), m.group(1)), value)


def parse_labels(text: str | None) -> dict[str, str]:
    if not text:
        return {}
    labels: dict[str, str] = {}
    position = 0
    while position < len(text):
        match = LABEL.match(text, position)
        assert match, f"bad label at {text[position:]!r}"
        assert match.group(1) not in labels, f"repeated label {match.group(1)}"
        labels[match.group(1)] = unescape(match.group(2))
        position = match.end()
        if position < len(text):
            assert text[position] == ",", f"expected a comma in {text!r}"
            position += 1
    return labels


def parse(text: str) -> dict[str, Family]:
    """Parse an exposition strictly; fail on anything the format does not allow."""
    assert text == "" or text.endswith("\n")
    families: dict[str, Family] = {}
    current: Family | None = None
    for line in text.splitlines():
        if help_match := HELP_LINE.fullmatch(line):
            name = help_match.group(1)
            assert name not in families, f"family {name} appears twice"
            current = families[name] = Family(name, help=help_match.group(2))
        elif type_match := TYPE_LINE.fullmatch(line):
            assert current is not None
            assert type_match.group(1) == current.name
            assert not current.type, "a second TYPE"
            assert not current.samples, "TYPE after a sample"
            current.type = type_match.group(2)
        else:
            sample = SAMPLE.fullmatch(line)
            assert sample, f"not a sample: {line!r}"
            assert current is not None
            assert current.type, "a sample before TYPE"
            name, labels, value = sample.group(1), sample.group(2), sample.group(3)
            assert name in {current.name + s for s in SUFFIXES[current.type]}, name
            assert VALUE.fullmatch(value), value
            current.samples.append((name, parse_labels(labels), float(value)))
    for family in families.values():
        assert family.samples, f"{family.name} has no sample"
        if family.type == "histogram":
            check_histogram(family)
    return families


def check_histogram(family: Family) -> None:
    series: dict[tuple[tuple[str, str], ...], list[tuple[float, float]]] = {}
    totals: dict[tuple[tuple[str, str], ...], dict[str, float]] = {}
    for name, found, value in family.samples:
        labels = dict(found)
        if name.endswith("_bucket"):
            bound = labels.pop("le")
            key = tuple(sorted(labels.items()))
            series.setdefault(key, []).append((float(bound), value))
        else:
            key = tuple(sorted(labels.items()))
            totals.setdefault(key, {})[name.rsplit("_", 1)[1]] = value
    assert series
    for key, buckets in series.items():
        bounds = [bound for bound, _ in buckets]
        counts = [count for _, count in buckets]
        assert bounds == sorted(bounds), "bounds out of order"
        assert math.isinf(bounds[-1]), "no +Inf bucket"
        assert counts == sorted(counts), "buckets not cumulative"
        assert totals[key]["count"] == counts[-1]
        assert "sum" in totals[key]


@pytest.fixture
def measured() -> Iterator[Metrics]:
    on = configure_metrics(TracingSettings(_env_file=None, metrics_enabled=True), "verve-api")
    assert on is not None
    yield on
    on.shutdown()


def test_an_empty_collection_renders_nothing() -> None:
    assert render_text(None) == ""
    assert parse("") == {}


def test_every_kind_of_instrument_parses_with_its_type(measured: Metrics) -> None:
    measured.http_request("GET", "/api/v1/people/{employee_id}", 200, 0.012)
    measured.http_request("GET", "/api/v1/people/{employee_id}", 404, 0.004)
    measured.http_request("POST", "other", 500, 12.0)
    measured.in_flight(1)
    measured.sse_connections("/api/v1/copilot/runs/{run_id}/stream", 1)
    measured.llm_call(
        model="llama-4-scout",
        purpose="synthesize",
        outcome="ok",
        input_tokens=812,
        output_tokens=64,
        seconds=0.3,
        failover_from="qwen3-32b",
    )
    measured.job_run("notify", "succeeded", 0.02)
    measured.guardrail_event("pii", "masked")
    measured.copilot_run("completed")

    families = parse(measured.render().decode())

    assert families["verve_http_requests_total"].type == "counter"
    assert families["verve_http_request_duration_seconds"].type == "histogram"
    assert families["verve_http_in_flight"].type == "gauge"
    assert families["verve_sse_connections"].type == "gauge"
    assert families["verve_llm_failovers_total"].samples == [
        ("verve_llm_failovers_total", {"from_model": "qwen3-32b"}, 1.0)
    ]
    assert families["verve_llm_tokens_total"].samples == [
        ("verve_llm_tokens_total", {"model": "llama-4-scout", "direction": "input"}, 812.0),
        ("verve_llm_tokens_total", {"model": "llama-4-scout", "direction": "output"}, 64.0),
    ]
    requests = families["verve_http_requests_total"].samples
    assert (
        "verve_http_requests_total",
        {"method": "GET", "route": "/api/v1/people/{employee_id}", "status_class": "4xx"},
        1.0,
    ) in requests
    for family in families.values():
        assert family.help.endswith(".")
        base = family.name.removesuffix("_total")
        assert family.type == BY_NAME[base].exposition_type


def test_histogram_buckets_are_the_contracts_and_cumulative(measured: Metrics) -> None:
    for seconds in (0.004, 0.2, 0.3, 0.3, 20.0):
        measured.llm_call(
            model="llama-4-scout",
            purpose="route",
            outcome="ok",
            input_tokens=0,
            output_tokens=0,
            seconds=seconds,
            failover_from=None,
        )

    family = parse(measured.render().decode())["verve_llm_call_duration_seconds"]

    buckets = [(labels["le"], value) for name, labels, value in family.samples if "le" in labels]
    assert [le for le, _ in buckets] == [*(repr(bound) for bound in BUCKETS), "+Inf"]
    assert dict(buckets)["0.005"] == 1
    assert dict(buckets)["0.25"] == 2
    assert dict(buckets)["0.3"] == 4
    assert dict(buckets)["10.0"] == 4
    assert dict(buckets)["+Inf"] == 5
    [total] = [value for name, _, value in family.samples if name.endswith("_sum")]
    assert total == pytest.approx(20.804)
    assert "verve_llm_tokens_total" not in parse(measured.render().decode())


def test_label_values_are_escaped_and_read_back_whole(measured: Metrics) -> None:
    awkward = 'say "hi"\\now\nnext'
    measured.guardrail_event(awkward, "blocked")

    text = measured.render().decode()

    assert 'check="say \\"hi\\"\\\\now\\nnext"' in text
    [(_, labels, value)] = parse(text)["verve_guardrail_events_total"].samples
    assert (labels, value) == ({"check": awkward, "action": "blocked"}, 1.0)


def test_escaping_covers_backslash_quote_and_newline_only() -> None:
    assert escape_label_value('a\\b"c\nd') == 'a\\\\b\\"c\\nd'
    assert escape_label_value("/api/v1/people/{employee_id}") == "/api/v1/people/{employee_id}"


def test_families_without_a_sample_are_left_out_and_the_api_zeroes_its_own(
    measured: Metrics,
) -> None:
    families = parse(measured.render().decode())

    assert set(families) == {
        "verve_http_in_flight",
        "verve_ai_bulkhead_in_use",
        "verve_ai_bulkhead_rejected_total",
        "verve_langfuse_spans_exported_total",
    }
    assert all(value == 0 for f in families.values() for _, _, value in f.samples)


def test_up_down_counters_go_down_and_samples_print_whole_numbers(measured: Metrics) -> None:
    measured.in_flight(1)
    measured.in_flight(1)
    measured.in_flight(-1)

    text = measured.render().decode()

    assert "verve_http_in_flight 1\n" in text
    assert parse(text)["verve_http_in_flight"].samples == [("verve_http_in_flight", {}, 1.0)]


def test_the_content_type_is_the_text_formats() -> None:
    assert CONTENT_TYPE == "text/plain; version=0.0.4; charset=utf-8"


@pytest.mark.parametrize(
    ("header", "allowed"),
    [
        (None, False),
        ("", False),
        ("Bearer wrong", False),
        ("Basic {token}", False),
        ("Bearer {token}", True),
        ("bearer {token}", True),
        ("Bearer {token}x", False),
    ],
)
def test_a_scrape_needs_the_bearer_token_when_one_is_set(
    header: str | None, *, allowed: bool
) -> None:
    token = secrets.token_urlsafe(24)
    presented = None if header is None else header.format(token=token)

    assert scrape_allowed(presented, token) is allowed
    assert scrape_allowed(presented, None) is True
