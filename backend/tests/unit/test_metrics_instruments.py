"""The instruments: every metric named once with bounded labels, and the live metrics' life."""

import re
from typing import Final

from opentelemetry import metrics as otel_metrics
from opentelemetry.sdk.metrics import MeterProvider

from verve.core.config import TracingSettings
from verve.metrics import INSTRUMENT_NAMES, NO_METRICS, configure_metrics, metrics
from verve.metrics.instruments import BY_NAME, INSTRUMENTS, Kind, LiveMetrics

METRIC_NAME: Final = re.compile(r"verve_[a-z_]+")
LABEL_NAME: Final = re.compile(r"[a-z][a-z_]*")


def test_every_metric_has_exactly_one_instrument() -> None:
    names = [instrument.name for instrument in INSTRUMENTS]

    assert sorted(names) == sorted(INSTRUMENT_NAMES)
    assert len(BY_NAME) == len(INSTRUMENTS)


def test_names_and_labels_are_valid_exposition_names() -> None:
    for instrument in INSTRUMENTS:
        assert METRIC_NAME.fullmatch(instrument.name), instrument.name
        assert not instrument.name.endswith("_total"), instrument.name
        assert all(LABEL_NAME.fullmatch(label) for label in instrument.labels), instrument.name
        assert len(set(instrument.labels)) == len(instrument.labels)
        assert "le" not in instrument.labels
        assert instrument.help.endswith(".")


def test_a_counter_prints_with_total_and_up_down_counters_as_gauges() -> None:
    requests = BY_NAME["verve_http_requests"]
    in_flight = BY_NAME["verve_http_in_flight"]
    durations = BY_NAME["verve_http_request_duration_seconds"]

    assert (requests.family, requests.exposition_type) == ("verve_http_requests_total", "counter")
    assert (in_flight.family, in_flight.exposition_type) == ("verve_http_in_flight", "gauge")
    assert (durations.family, durations.exposition_type) == (
        "verve_http_request_duration_seconds",
        "histogram",
    )
    assert durations.kind is Kind.HISTOGRAM


def test_the_labels_are_those_the_dashboards_read() -> None:
    labels = {instrument.name: instrument.labels for instrument in INSTRUMENTS}

    assert labels["verve_http_requests"] == ("method", "route", "status_class")
    assert labels["verve_llm_calls"] == ("model", "purpose", "outcome")
    assert labels["verve_db_pool_connections"] == ("pool", "state")
    assert labels["verve_job_runs"] == ("task", "outcome")
    assert labels["verve_langfuse_spans_dropped"] == ("reason",)
    assert labels["verve_langfuse_spans_exported"] == ()


def on() -> TracingSettings:
    return TracingSettings(_env_file=None, metrics_enabled=True)


def test_off_there_are_no_metrics_and_recording_does_nothing() -> None:
    assert configure_metrics(TracingSettings(_env_file=None), "verve-api") is None
    measured = metrics()

    measured.http_request("GET", "other", 200, 0.1)
    measured.copilot_run("completed")
    measured.langfuse_dropped("daily_cap", 3)

    assert measured is NO_METRICS
    assert measured.render() == b""


def test_on_the_live_metrics_are_given_until_they_shut_down() -> None:
    measured = configure_metrics(on(), "verve-worker")
    assert isinstance(measured, LiveMetrics)
    closed: list[str] = []
    measured.attach(lambda: closed.append("endpoint"))

    assert metrics() is measured
    measured.shutdown()

    assert metrics() is NO_METRICS
    assert closed == ["endpoint"]


def test_configuring_again_shuts_the_earlier_metrics_down() -> None:
    first = configure_metrics(on(), "verve-api")
    second = configure_metrics(on(), "verve-api")
    assert first is not None
    assert second is not None
    try:
        assert metrics() is second
        first.shutdown()
        assert metrics() is second
    finally:
        second.shutdown()


def test_the_meter_provider_is_never_the_global_one() -> None:
    measured = configure_metrics(on(), "verve-api")
    assert measured is not None
    try:
        assert not isinstance(otel_metrics.get_meter_provider(), MeterProvider)
    finally:
        measured.shutdown()


def test_the_worker_zeroes_nothing_and_a_negative_duration_counts_as_zero() -> None:
    measured = configure_metrics(on(), "verve-worker")
    assert measured is not None
    try:
        assert measured.render() == b""
        measured.job_run("notify", "failed", -0.5)
        text = measured.render().decode()
    finally:
        measured.shutdown()

    assert 'verve_job_duration_seconds_sum{task="notify",outcome="failed"} 0.0' in text
    assert 'verve_job_runs_total{task="notify",outcome="failed"} 1' in text


def test_an_event_stream_is_counted_but_not_timed() -> None:
    measured = configure_metrics(on(), "verve-api")
    assert measured is not None
    try:
        measured.http_request("GET", "/api/v1/copilot/runs/{run_id}/events", 200, None)
        text = measured.render().decode()
    finally:
        measured.shutdown()

    assert "verve_http_requests_total{" in text
    assert "verve_http_request_duration_seconds" not in text
